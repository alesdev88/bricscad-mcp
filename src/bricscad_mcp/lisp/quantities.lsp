;; Quantities, block schedules and drawing signatures for comparison. Nothing here changes
;; the drawing. Relies on read.lsp. Python adds up, groups and writes CSV.

;; ---- Measuring ----

(defun mcp:safe (function args / value)
  (setq value (vl-catch-all-apply function args))
  (if (vl-catch-all-error-p value) nil value)
)

;; Length for curves; area for closed curves, hatches and regions. nil when it has neither.
(defun mcp:measure (entity / kind object closed length area)
  (setq kind (mcp:group 0 (entget entity))
        object (vlax-ename->vla-object entity))
  (cond
    ((member kind '("LINE" "ARC" "CIRCLE" "ELLIPSE" "SPLINE" "LWPOLYLINE" "POLYLINE"))
     (setq length (mcp:safe 'vlax-curve-getdistatparam (list entity (mcp:safe 'vlax-curve-getendparam (list entity))))
           closed (or (member kind '("CIRCLE")) (mcp:safe 'vlax-curve-isclosed (list entity))))
     (if closed (setq area (mcp:safe 'vla-get-area (list object)))))
    ((= kind "HATCH")
     (setq area (mcp:safe 'vla-get-area (list object))
           closed T))
    ((= kind "REGION")
     (setq area (mcp:safe 'vla-get-area (list object))
           length (mcp:safe 'vla-get-perimeter (list object))
           closed T))
  )
  (if (or length area)
    (mcp:obj
      (list
        (cons "handle" (mcp:handle entity))
        (cons "type" kind)
        (cons "layer" (mcp:group 8 (entget entity)))
        (cons "layout" (mcp:layout-of (entget entity)))
        (cons "closed" (mcp:bool closed))
        (cons "length" length)
        (cons "area" area)
      )
    )
  )
)

(defun mcp:measure-entities (types layer window layout / found skipped item)
  (setq skipped 0)
  (foreach entity (mcp:selection-list (mcp:select (mcp:entity-filter types layer nil layout)))
    (if (or (null window) (mcp:overlaps-p (mcp:bounding-box entity) window))
      (if (setq item (mcp:measure entity))
        (setq found (cons item found))
        (setq skipped (1+ skipped))
      )
    )
  )
  (mcp:obj
    (list
      (cons "items" (mcp:arr (reverse found)))
      (cons "skipped" skipped)
      (cons "units" (getvar "INSUNITS"))
    )
  )
)

;; ---- Block inserts ----

(defun mcp:xref-name-p (name / record)
  (setq record (tblsearch "BLOCK" name))
  (and record (/= (logand (mcp:group 70 record) 4) 0))
)

;; Every insert of a named block, dynamic ones by their own name, without xrefs and
;; BricsCAD's anonymous blocks.
(defun mcp:block-inserts (block layout / sources filter inserts data name out)
  (setq sources (mcp:dynamic-block-sources (mcp:block-records))
        filter (list '(0 . "INSERT")))
  (if layout (setq filter (append filter (list (cons 410 layout)))))
  (setq inserts
    (if block
      (mcp:select-by-block filter block sources)
      (mcp:selection-list (ssget "_X" filter))
    )
  )
  (foreach insert inserts
    (setq data (entget insert)
          name (mcp:source-name (mcp:group 2 data) sources))
    (if (not (or (= (substr name 1 1) "*") (mcp:xref-name-p name)))
      (setq out
        (cons
          (mcp:obj
            (list
              (cons "handle" (mcp:group 5 data))
              (cons "block" name)
              (cons "layer" (mcp:group 8 data))
              (cons "layout" (mcp:layout-of data))
              (cons "position" (mcp:group 10 data))
              (cons "rotation" (mcp:group 50 data))
              (cons "scale" (list (cond ((mcp:group 41 data)) (1.0)) (cond ((mcp:group 42 data)) (1.0))))
              (cons "attributes"
                (mcp:obj
                  (mapcar
                    '(lambda (attribute / values)
                       (setq values (entget attribute))
                       (cons (mcp:group 2 values) (mcp:group 1 values)))
                    (mcp:insert-attributes insert))))
            )
          )
          out))
    )
  )
  (mcp:obj (list (cons "items" (mcp:arr (reverse out)))))
)

;; ---- Signatures for comparing drawings ----

;; Entity names and handles change from one session to the next, so they are left out, and so
;; are the anonymous block names of dimensions. An insert goes by its block's own name and
;; carries its attributes; an old-style polyline carries its vertices.
(defun mcp:signature-data (entity sources / data kind out sub)
  (setq data (entget entity)
        kind (mcp:group 0 data))
  (foreach pair data
    (cond
      ((member (car pair) '(-1 5 102 330 360 410)))
      ((= (type (cdr pair)) 'ENAME))
      ((and (= (car pair) 2) (= kind "DIMENSION")))
      ((and (= (car pair) 2) (= kind "INSERT")) (setq out (cons (cons 2 (mcp:source-name (cdr pair) sources)) out)))
      (T (setq out (cons pair out)))
    )
  )
  (setq sub (entnext entity))
  (while (and sub (member (mcp:group 0 (entget sub)) '("ATTRIB" "VERTEX")))
    (setq out (append (list (if (= (mcp:group 0 (entget sub)) "ATTRIB")
                              (cons 1 (strcat (mcp:group 2 (entget sub)) "=" (mcp:group 1 (entget sub))))
                              (cons 10 (mcp:group 10 (entget sub)))))
                      out)
          sub (entnext sub))
  )
  (reverse out)
)

(defun mcp:drawing-signatures (/ sources out data)
  (setq sources (mcp:dynamic-block-sources (mcp:block-records)))
  (foreach entity (mcp:selection-list (ssget "_X"))
    (setq data (entget entity)
          out (cons
                (list (mcp:group 5 data) (mcp:group 0 data) (mcp:group 8 data) (mcp:layout-of data)
                      (mcp:signature-data entity sources))
                out))
  )
  (mcp:obj
    (list
      (cons "drawing" (strcat (getvar "DWGPREFIX") (getvar "DWGNAME")))
      (cons "entities" (mcp:arr (reverse out)))
      (cons "layers" (mcp:arr (mcp:table-names "LAYER")))
      (cons "blocks" (mcp:arr (vl-remove-if '(lambda (name) (= (substr name 1 1) "*")) (mcp:table-names "BLOCK"))))
    )
  )
)
