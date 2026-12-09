;; More entity types for mcp:create-entities in edit.lsp. Each mcp:make-<kind> takes the layer,
;; the layout name and the values Python sent, and returns the new entity's name.
;; AddSpline and AddMLeader refuse arrays built with vlax-make-safearray (E_INVALIDARG),
;; but take plain lists through vlax-invoke.

(defun mcp:make-ellipse (layer layout center axis ratio start-parameter end-parameter)
  (mcp:entmake-on "ELLIPSE" "AcDbEllipse" layer layout
    (list (cons 10 center) (cons 11 axis) '(210 0.0 0.0 1.0) (cons 40 ratio)
          (cons 41 start-parameter) (cons 42 end-parameter))
  )
)

(defun mcp:make-point (layer layout position)
  (mcp:entmake-on "POINT" "AcDbPoint" layer layout (list (cons 10 position)))
)

;; Zero tangents let BricsCAD choose them.
(defun mcp:make-spline (layer layout fit-points)
  (mcp:finish-object
    (vlax-invoke (mcp:space-object layout) 'AddSpline fit-points '(0.0 0.0 0.0) '(0.0 0.0 0.0))
    layer
  )
)

;; The first point is the arrow tip, the last is where the text sits.
(defun mcp:make-multileader (layer layout points text / object)
  (setq object (vlax-invoke (mcp:space-object layout) 'AddMLeader points 0))
  (vla-put-textstring object text)
  (mcp:finish-object object layer)
)

(defun mcp:make-angular-dimension (layer layout center start end line-point)
  (mcp:finish-object
    (vla-adddim3pointangular (mcp:space-object layout)
      (vlax-3d-point center) (vlax-3d-point start) (vlax-3d-point end) (vlax-3d-point line-point))
    layer
  )
)

(defun mcp:make-radial-dimension (layer layout center chord-point leader-length)
  (mcp:finish-object
    (vla-adddimradial (mcp:space-object layout) (vlax-3d-point center) (vlax-3d-point chord-point) leader-length)
    layer
  )
)

(defun mcp:make-diameter-dimension (layer layout chord-point far-chord-point leader-length)
  (mcp:finish-object
    (vla-adddimdiametric (mcp:space-object layout)
      (vlax-3d-point chord-point) (vlax-3d-point far-chord-point) leader-length)
    layer
  )
)

(defun mcp:make-table (layer layout position rows columns row-height column-width cells text-height / table row column)
  (setq table (vla-addtable (mcp:space-object layout) (vlax-3d-point position) rows columns row-height column-width)
        row 0)
  (foreach values cells
    (setq column 0)
    (foreach value values
      (if (/= value "") (vla-settext table row column value))
      (if text-height (vla-setcelltextheight table row column text-height))
      (setq column (1+ column))
    )
    (setq row (1+ row))
  )
  (mcp:finish-object table layer)
)

;; WIPEOUT has no LISP function and needs image data entmake cannot write, so it turns a
;; polyline into a wipeout and erases the polyline. It works only in the current space.
(defun mcp:make-wipeout (layer layout points / outline last made)
  (if (not (mcp:same-name-p layout (getvar "CTAB")))
    (mcp:fail (strcat "A wipeout goes only on the current layout, " (getvar "CTAB") "."))
  )
  (setq outline (mcp:make-polyline layer layout points nil T 0.0)
        last (entlast))
  (command "_.WIPEOUT" "_P" outline "_Y")
  (mcp:cancel-command)
  (setq made (mcp:entities-after last))
  (if (or (/= (length made) 1) (/= (mcp:group 0 (entget (car made))) "WIPEOUT"))
    (mcp:fail "BricsCAD could not make the wipeout.")
  )
  (if (entget outline) (entdel outline))
  (mcp:finish-object (vlax-ename->vla-object (car made)) layer)
)
