;; Runs requests from the queue folder, one at a time. See bridge.py for the protocol.
(vl-load-com)

;; About two minutes at two polls a second. The server reports in every 30 seconds.
(setq *mcp-quiet-polls* 240)
(setq *mcp-unchanged-polls* 0)
(setq *mcp-last-alive* nil)
(setq *mcp-pending-error* nil)
(setq *mcp-connected* nil)
(setq *mcp-user-selection* nil)
(setq *mcp-select-on-exit* nil)

(defun mcp:path (name) (strcat *mcp-dir* name))

(defun mcp:write-file (path text / file)
  (setq file (open path "w" "utf8"))
  (princ text file)
  (close file)
)

;; ---- Helpers tools rely on ----

(defun mcp:documents () (vla-get-documents (vlax-get-acad-object)))
(defun mcp:active-document () (vla-get-activedocument (vlax-get-acad-object)))
(defun mcp:current-drawing () (getvar "DWGNAME"))

;; How this LISP holds text. The code of c-caron is 269 where LISP supports Unicode, and
;; a single byte where it uses the system code page instead, as on Windows.
(defun mcp:text-encoding () (list (ascii (chr 269)) (getvar "SYSCODEPAGE")))

(defun mcp:unsaved-count (/ count)
  (setq count 0)
  (vlax-for document (mcp:documents)
    (if (= (vla-get-saved document) :vlax-false) (setq count (1+ count)))
  )
  count
)

;; Sets variables, evaluates a source string, and always restores them.
(defun mcp:with-vars (pairs source / saved result)
  (setq saved (mapcar (function (lambda (pair) (list (car pair) (getvar (car pair))))) pairs))
  (foreach pair pairs (setvar (car pair) (cadr pair)))
  (setq result (vl-catch-all-apply 'eval (list (read source))))
  (mcp:cancel-command)
  (foreach pair saved (setvar (car pair) (cadr pair)))
  (if (vl-catch-all-error-p result)
    (progn
      (setq *mcp-pending-error* (vl-catch-all-error-message result))
      (exit)
    )
  )
  result
)

(defun mcp:cancel-command (/ tries)
  (setq tries 0)
  (while (and (> (getvar "CMDACTIVE") 0) (< tries 5))
    (command)
    (setq tries (1+ tries))
  )
)

;; ---- Server health ----

;; Counts polls rather than comparing clocks. After a computer sleeps, the file looks old,
;; but no polls have passed, so the server gets its normal chance to report in.
(defun mcp:server-quiet-p (/ seen)
  (setq seen (vl-file-systime (mcp:path "server.alive")))
  (if (equal seen *mcp-last-alive*)
    (setq *mcp-unchanged-polls* (1+ *mcp-unchanged-polls*))
    (setq *mcp-last-alive* seen
          *mcp-unchanged-polls* 0)
  )
  (>= *mcp-unchanged-polls* *mcp-quiet-polls*)
)

;; ---- Requests ----

(defun mcp:millis (/ value)
  (setq value (vl-catch-all-apply 'getvar '("MILLISECS")))
  (if (= (type value) 'INT) value 0)
)

(defun mcp:reply-text (id ok result message elapsed)
  (strcat "{\"id\":" (mcp:json-string id)
          ",\"ok\":" (if ok "true" "false")
          ",\"result\":" result
          ",\"error\":" (if message (mcp:json-string message) "null")
          ",\"elapsed_ms\":" (itoa elapsed)
          "}")
)

(defun mcp:run-request (name / id request running started value failed message encoded temporary)
  (setq id (vl-filename-base name)
        request (mcp:path name)
        running (mcp:path (strcat id ".run")))
  (if (vl-file-rename request running)
    (progn
      (setq started (mcp:millis)
            *mcp-pending-error* nil
            value (vl-catch-all-apply 'load (list running))
            failed (vl-catch-all-error-p value))
      (if failed
        (setq message (cond (*mcp-pending-error*) ((vl-catch-all-error-message value)))))
      (mcp:cancel-command)
      (if (not failed)
        (progn
          (setq encoded (vl-catch-all-apply 'mcp:json (list value)))
          (if (vl-catch-all-error-p encoded)
            (setq failed T
                  message (strcat "Could not encode the result: " (vl-catch-all-error-message encoded))
                  encoded "null"))
        )
        (setq encoded "null")
      )
      (setq temporary (mcp:path (strcat id ".reply")))
      (mcp:write-file temporary
        (mcp:reply-text id (not failed) encoded message (- (mcp:millis) started)))
      (vl-file-rename temporary (mcp:path (strcat id ".json")))
      (vl-file-delete running)
    )
  )
)

;; ---- Loop ----

;; The server's own copy: listens until told to stop, then quits if nothing would be lost.
(defun mcp:listen (directory)
  (setq *mcp-dir* directory
        *mcp-connected* nil)
  (mcp:loop)
  (mcp:quit-if-safe)
  (princ)
)

;; Runs requests until there is a reason to stop, and returns it: quit, quiet or idle.
(defun mcp:loop (/ state names)
  (setq *mcp-idle-polls* 0)
  (while (null state)
    (mcp:write-file (mcp:path "heartbeat") "beat")
    (cond
      ((findfile (mcp:path "quit.flag")) (setq state 'quit))
      ((mcp:server-quiet-p) (setq state 'quiet))
      ((and *mcp-connected* (>= *mcp-idle-polls* *mcp-idle-limit*)) (setq state 'idle))
      (T
       (setq names (vl-sort (vl-directory-files *mcp-dir* "*.lsp" 1) '<))
       (if names
         (progn
           (if *mcp-connected* (mcp:connect-tidy))
           (foreach name names (mcp:run-request name))
           (setq *mcp-idle-polls* 0)
           (if *mcp-connected* (mcp:refresh))
         )
         (setq *mcp-idle-polls* (1+ *mcp-idle-polls*))
       )
       (mcp:idle)
      )
    )
  )
  state
)

;; Waits between polls, about two a second. On macOS the window takes no input and no Esc while
;; the loop runs, whichever wait it uses; after (sleep) it took about a minute to catch up, after
;; _.DELAY it was back at once (hand tests, V26.1, 08.12.2026). Each _.DELAY is an undo step, so
;; in the user's own drawing an idle stretch starts with a mark, and mcp:connect-tidy removes it.
(defun mcp:idle ()
  (if *mcp-connected* (mcp:connect-mark-idle))
  (command "_.DELAY" 250)
)

(defun mcp:refresh ()
  (vl-catch-all-apply 'vla-update (list (vlax-get-acad-object)))
)

;; ---- Connect mode: the user's own BricsCAD ----

;; Started by MCPCONNECT, which the server's mcp-connect.lsp defines. It ends the loop when the
;; server asks, when the server goes quiet, after about a minute without a request, or on Esc
;; where BricsCAD passes it through (not on macOS). The user cannot use the window meanwhile, so
;; the connection is a short hand-off. It never closes a drawing or BricsCAD.
(setq *mcp-idle-limit* 120)

(defun mcp:connect-listen (directory / state)
  ;; What the user had selected when they typed MCPCONNECT, before any command clears it.
  (setq *mcp-user-selection* (mcp:implied-handles)
        *mcp-select-on-exit* nil)
  (setq *mcp-dir* directory
        *mcp-connected* T
        *mcp-connect-edits* nil
        *mcp-idle-mark* nil
        *mcp-unchanged-polls* 0
        *mcp-last-alive* nil)
  (mcp:connect-clear-queue)
  (setq state (mcp:loop))
  (mcp:connect-end)
  state
)

;; Anything left here is from an earlier connection and must not run now.
(defun mcp:connect-clear-queue ()
  (foreach pattern '("*.lsp" "*.run" "*.json" "*.reply" "quit.flag" "discard.flag")
    (foreach name (vl-directory-files *mcp-dir* pattern 1)
      (vl-file-delete (mcp:path name))
    )
  )
)

;; ---- Connect mode: keeping the user's undo history clean ----

;; Undo marks work only with full undo on: not with UNDO Control None or One.
(defun mcp:undo-marks-p (/ control)
  (setq control (getvar "UNDOCTL"))
  (and (= (logand control 1) 1) (= (logand control 2) 0))
)

;; The document the idle mark is in. It is set before the first _.DELAY of an idle stretch.
(setq *mcp-idle-mark* nil)

(defun mcp:connect-mark-idle ()
  (if (and (null *mcp-idle-mark*) (mcp:undo-marks-p))
    (progn
      (mcp:command-safe '("_.UNDO" "_Mark"))
      (setq *mcp-idle-mark* (mcp:connect-document))
    )
  )
)

;; Undoes back to the idle mark, which takes away only _.DELAY steps: the user can run no other
;; command while the loop runs. A zoom or pan they made meanwhile is undone too, so the view
;; they left is put back. Runs before each request and when the connection ends, Esc included.
(defun mcp:connect-tidy (/ center height)
  (if (and *mcp-idle-mark* (= *mcp-idle-mark* (mcp:connect-document)))
    (progn
      (setq center (getvar "VIEWCTR")
            height (getvar "VIEWSIZE"))
      (mcp:command-safe '("_.UNDO" "_Back"))
      (if (not (and (equal center (getvar "VIEWCTR") 1e-9) (equal height (getvar "VIEWSIZE") 1e-9)))
        (mcp:command-safe (list "_.ZOOM" "_C" center height))
      )
    )
  )
  (setq *mcp-idle-mark* nil)
)

;; command-s also works in an *error* handler, after Esc, where command may not.
(defun mcp:command-safe (arguments)
  (if command-s (apply 'command-s arguments) (apply 'command arguments))
)

;; ---- Connect mode: the user's selection ----

(defun mcp:implied-handles (/ selection index out)
  (setq selection (ssget "_I"))
  (if selection
    (progn
      (setq index (sslength selection))
      (while (> index 0)
        (setq index (1- index)
              out (cons (cdr (assoc 5 (entget (ssname selection index)))) out))
      )
    )
  )
  out
)

;; Selects these for the user once the window is theirs again, so they see what changed.
(defun mcp:connect-select-on-exit (/ selection entity)
  (if *mcp-select-on-exit*
    (progn
      (setq selection (ssadd))
      (foreach handle *mcp-select-on-exit*
        (setq entity (handent handle))
        (if (and entity (entget entity)) (ssadd entity selection))
      )
      (if (> (sslength selection) 0) (sssetfirst nil selection))
      (setq *mcp-select-on-exit* nil)
    )
  )
)

;; No heartbeat tells the server at once that nobody is listening.
(defun mcp:connect-end ()
  (mcp:connect-tidy)
  (mcp:connect-select-on-exit)
  (if *mcp-dir*
    (progn
      (vl-file-delete (mcp:path "heartbeat"))
      (vl-file-delete (mcp:path "quit.flag"))
    )
  )
  (setq *mcp-connected* nil)
)

;; Edits made in this connection, per document. bricscad_undo goes no further back than these,
;; so it never undoes the user's own work.
(defun mcp:connect-document () (strcat (getvar "DWGPREFIX") (getvar "DWGNAME")))

(defun mcp:connect-count-edit (step / document entry)
  (setq document (mcp:connect-document)
        entry (assoc document *mcp-connect-edits*))
  (if entry
    (setq *mcp-connect-edits* (subst (cons document (+ (cdr entry) step)) entry *mcp-connect-edits*))
    (setq *mcp-connect-edits* (cons (cons document (max 0 step)) *mcp-connect-edits*))
  )
)

(defun mcp:connect-edit-count (/ entry)
  (setq entry (assoc (mcp:connect-document) *mcp-connect-edits*))
  (if entry (cdr entry) 0)
)

;; Called on request and when the server has gone quiet, so no idle copy is left behind.
;; Never prompts: stays open if there is work to keep and nobody asked to discard it.
(defun mcp:quit-if-safe ()
  (cond
    ((findfile (mcp:path "discard.flag"))
     (mcp:discard-other-documents)
     (command "_.QUIT" "_Y"))
    ((= (mcp:unsaved-count) 0) (command "_.QUIT"))
  )
)

;; _.QUIT _Y answers for one document only, and another modified one would then prompt.
(defun mcp:discard-other-documents (/ active others)
  (setq active (mcp:active-document))
  (vlax-for document (mcp:documents)
    (if (not (equal document active)) (setq others (cons document others)))
  )
  (foreach document others (vla-close document :vlax-false))
)
