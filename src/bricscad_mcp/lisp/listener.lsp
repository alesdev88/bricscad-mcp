;; Runs requests from the queue folder, one at a time. See bridge.py for the protocol.
(vl-load-com)

;; About two minutes at two polls a second. The server reports in every 30 seconds.
(setq *mcp-quiet-polls* 240)
(setq *mcp-unchanged-polls* 0)
(setq *mcp-last-alive* nil)
(setq *mcp-pending-error* nil)
(setq *mcp-connected* nil)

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

;; Waits between polls, about two a second either way. _.DELAY lets the window repaint, but each
;; one is an undo step, so in the user's own drawing the loop sleeps instead.
(defun mcp:idle ()
  (if *mcp-connected* (sleep 500) (command "_.DELAY" 250))
)

(defun mcp:refresh ()
  (vl-catch-all-apply 'vla-update (list (vlax-get-acad-object)))
)

;; ---- Connect mode: the user's own BricsCAD ----

;; Started by MCPCONNECT, which the server's mcp-connect.lsp defines. It ends the loop on Esc,
;; when the server asks, when the server goes quiet, or after about ten minutes without a
;; request. It never closes a drawing or BricsCAD.
(setq *mcp-idle-limit* 1200)

(defun mcp:connect-listen (directory / state)
  (setq *mcp-dir* directory
        *mcp-connected* T
        *mcp-connect-edits* nil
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

;; No heartbeat tells the server at once that nobody is listening.
(defun mcp:connect-end ()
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
