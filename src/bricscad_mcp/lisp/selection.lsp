;; The user's selection in connect mode. Relies on read.lsp and listener.lsp.

(defun mcp:user-selection (/ entity items gone)
  (foreach handle *mcp-user-selection*
    (setq entity (handent handle))
    (if (and entity (entget entity))
      (setq items (cons (mcp:entity-item entity) items))
      (setq gone (cons handle gone))
    )
  )
  (mcp:obj
    (list
      (cons "connected" (mcp:bool *mcp-connected*))
      (cons "count" (length items))
      (cons "items" (mcp:arr (reverse items)))
      (cons "gone" (mcp:arr (reverse gone)))
    )
  )
)

(defun mcp:select-on-exit (handles / entity)
  (if (not *mcp-connected*)
    (mcp:fail "Only in the user's own BricsCAD, after bricscad_connect.")
  )
  (foreach handle handles
    (setq entity (vl-catch-all-apply 'handent (list handle)))
    (if (not (and (= (type entity) 'ENAME) (entget entity)))
      (mcp:fail (strcat "No entity has the handle " handle "."))
    )
  )
  (setq *mcp-select-on-exit* handles)
  (mcp:obj (list (cons "will_select" (length handles))))
)
