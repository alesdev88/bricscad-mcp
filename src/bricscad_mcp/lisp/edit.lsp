;; Drawing and editing. Relies on the helpers in read.lsp.

;; Every edit runs through here: one undo step on success, no change at all on failure.
;; Only marks work. _.UNDO with a count undoes the listener's own _.DELAY instead.
;; In connect mode it also counts the edit, for mcp:undo.
(defun mcp:edit (worker args / result message)
  (command "_.UNDO" "_Mark")
  (setq *mcp-pending-error* nil
        result (vl-catch-all-apply worker args))
  (if (vl-catch-all-error-p result)
    (progn
      (setq message (cond (*mcp-pending-error*) ((vl-catch-all-error-message result))))
      (mcp:cancel-command)
      (command "_.UNDO" "_Back")
      (setq *mcp-pending-error* message)
      (exit)
    )
  )
  (if *mcp-connected* (mcp:connect-count-edit 1))
  result
)

;; _Back prompts only when no mark is left, and answering No keeps the drawing as it is.
;; In the user's own drawing it goes no further back than this connection's edits, because
;; _Back would also undo the user's work back to a mark of their own.
(defun mcp:undo (steps / undone remaining)
  (setq undone 0
        remaining (if *mcp-connected* (min steps (mcp:connect-edit-count)) steps))
  (while (> remaining 0)
    (command "_.UNDO" "_Back")
    (if (> (getvar "CMDACTIVE") 0)
      (progn
        (command "_N")
        (setq remaining 0)
      )
      (setq undone (1+ undone)
            remaining (1- remaining))
    )
  )
  (if *mcp-connected* (mcp:connect-count-edit (- undone)))
  (mcp:obj (list (cons "undone" undone) (cons "requested" steps)))
)

;; ---- Choosing what to edit ----

(defun mcp:layer-locked-p (name)
  (= (logand (mcp:group 70 (tblsearch "LAYER" name)) 4) 4)
)

;; An erased entity has no data, which is what stops entdel from restoring it.
;; Layer locks are checked here because vla-move ignores them and entdel fails silently.
(defun mcp:edit-target (handle / entity data kind layer)
  (setq entity (vl-catch-all-apply 'handent (list handle)))
  (if (= (type entity) 'ENAME) (setq data (entget entity)))
  (if (null data) (mcp:fail (strcat "No entity has the handle " handle ".")))
  (setq kind (mcp:group 0 data)
        layer (mcp:group 8 data))
  (if (= kind "ATTRIB")
    (mcp:fail (strcat handle " is an attribute. Change attribute values with bricscad_set_attributes."))
  )
  (if (member kind '("VERTEX" "SEQEND"))
    (mcp:fail (strcat handle " is part of another entity. Use that entity's handle."))
  )
  (if (mcp:layer-locked-p layer)
    (mcp:fail (strcat "Layer " layer " is locked. Unlock it with bricscad_set_layer."))
  )
  entity
)

(defun mcp:edit-targets (handles)
  (mapcar 'mcp:edit-target handles)
)

;; ---- Erase ----

(defun mcp:erase-entities-now (handles / targets)
  (setq targets (mcp:edit-targets handles))
  (foreach entity targets
    (if (null (entdel entity)) (mcp:fail "BricsCAD refused to erase an entity."))
  )
  (mcp:obj (list (cons "erased" (length targets))))
)

(defun mcp:erase-entities (handles)
  (mcp:edit 'mcp:erase-entities-now (list handles))
)

;; ---- Layers ----

;; entmake would create a missing layer without saying so.
(defun mcp:require-layer (name)
  (if (tblsearch "LAYER" name)
    name
    (mcp:fail (strcat "Layer " name " does not exist. Create it with bricscad_set_layer."))
  )
)

;; The table collections (Layers, Linetypes, Blocks) cannot Add or Load on BricsCAD V25:
;; they come back as a plain IAcadObject. Commands and entmake work on every version.
(defun mcp:ensure-linetype (name)
  (if (not (tblsearch "LTYPE" name))
    (progn
      (command "_.-LINETYPE" "_Load" name "iso.lin" "")
      (while (> (getvar "CMDACTIVE") 0) (command))
      (if (not (tblsearch "LTYPE" name))
        (mcp:fail (strcat "Linetype " name " is not in this drawing or in iso.lin."))
      )
    )
  )
)

(defun mcp:same-name-p (first second)
  (= (strcase first) (strcase second))
)

(defun mcp:switch-value (switch)
  (if (= switch 1) :vlax-true :vlax-false)
)

(defun mcp:rename-layer (layer name new-name)
  (if (member (strcase name) '("0" "DEFPOINTS"))
    (mcp:fail (strcat "Layer " name " cannot be renamed."))
  )
  (if (and (tblsearch "LAYER" new-name) (not (mcp:same-name-p name new-name)))
    (mcp:fail (strcat "A layer named " new-name " already exists."))
  )
  (vla-put-name layer new-name)
)

(defun mcp:set-layer-now (name new-name color linetype on frozen locked / created layer)
  (setq created (null (tblsearch "LAYER" name)))
  (if (and created new-name) (mcp:require-layer name))
  (if (and created
           (not (entmake
                  (list '(0 . "LAYER") '(100 . "AcDbSymbolTableRecord") '(100 . "AcDbLayerTableRecord")
                        (cons 2 name) '(70 . 0) '(62 . 7) '(6 . "Continuous")))))
    (mcp:fail (strcat "BricsCAD could not create layer " name "."))
  )
  (setq layer (vlax-ename->vla-object (tblobjname "LAYER" name)))
  (if color (vla-put-color layer color))
  (if linetype
    (progn
      (mcp:ensure-linetype linetype)
      (vla-put-linetype layer linetype)
    )
  )
  (if on (vla-put-layeron layer (mcp:switch-value on)))
  (if (and (= frozen 1) (mcp:same-name-p name (getvar "CLAYER")))
    (mcp:fail (strcat "Layer " name " is the current layer and cannot be frozen."))
  )
  (if frozen (vla-put-freeze layer (mcp:switch-value frozen)))
  (if locked (vla-put-lock layer (mcp:switch-value locked)))
  (if new-name (mcp:rename-layer layer name new-name))
  (mcp:obj
    (list
      (cons "layer" (mcp:layer-item (tblsearch "LAYER" (if new-name new-name name))))
      (cons "created" (mcp:bool created))
    )
  )
)

(defun mcp:set-layer (name new-name color linetype on frozen locked)
  (mcp:edit 'mcp:set-layer-now (list name new-name color linetype on frozen locked))
)

;; ---- Modify ----

(defun mcp:set-entity-text (object kind text line-break)
  (if (not (vlax-property-available-p object 'TextString))
    (mcp:fail (strcat kind " has no text."))
  )
  (if (and (= kind "TEXT") line-break)
    (mcp:fail "TEXT holds one line. Use MTEXT for line breaks.")
  )
  (vla-put-textstring object text)
)

(defun mcp:modify-entities-now (handles move rotate scale layer color linetype text line-break / targets object)
  (setq targets (mcp:edit-targets handles))
  (if layer (mcp:require-layer layer))
  (if linetype (mcp:ensure-linetype linetype))
  (foreach entity targets
    (setq object (vlax-ename->vla-object entity))
    (if layer (vla-put-layer object layer))
    (if color (vla-put-color object color))
    (if linetype (vla-put-linetype object linetype))
    (if text (mcp:set-entity-text object (mcp:group 0 (entget entity)) text line-break))
    (if move (vla-move object (vlax-3d-point '(0.0 0.0 0.0)) (vlax-3d-point move)))
    (if rotate (vla-rotate object (vlax-3d-point (cadr rotate)) (car rotate)))
    (if scale (vla-scaleentity object (vlax-3d-point (cadr scale)) (car scale)))
  )
  (mcp:obj (list (cons "modified" (length targets))))
)

(defun mcp:modify-entities (handles move rotate scale layer color linetype text line-break)
  (mcp:edit 'mcp:modify-entities-now (list handles move rotate scale layer color linetype text line-break))
)

;; ---- Attributes ----

;; pairs is a list of (tag text). Sets every attribute with that tag and returns how many.
;; The attributes come from the ATTRIB entities after the insert (mcp:insert-attributes in
;; read.lsp), not from the COM attribute array: turning that into a list crashes BricsCAD V25.
(defun mcp:apply-attribute-values (object pairs / attributes count matched)
  (setq attributes (mapcar 'vlax-ename->vla-object (mcp:insert-attributes (vlax-vla-object->ename object)))
        count 0)
  (foreach pair pairs
    (setq matched nil)
    (foreach attribute attributes
      (if (mcp:same-name-p (vla-get-tagstring attribute) (car pair))
        (progn
          (vla-put-textstring attribute (cadr pair))
          (setq matched T
                count (1+ count))
        )
      )
    )
    (if (not matched)
      (mcp:fail
        (strcat "No attribute " (car pair) " on this insert. It has: "
                (mcp:join (mapcar 'vla-get-tagstring attributes) ", ") "."))
    )
  )
  count
)

(defun mcp:attribute-insert (handle entity / object)
  (if (= (mcp:group 0 (entget entity)) "INSERT") (setq object (vlax-ename->vla-object entity)))
  (if (or (null object) (= (vla-get-hasattributes object) :vlax-false))
    (mcp:fail (strcat handle " is not a block insert with attributes."))
  )
  object
)

(defun mcp:set-attributes-now (updates / targets count)
  (setq targets (mcp:edit-targets (mapcar 'car updates))
        count 0)
  (foreach pair (mapcar 'cons updates targets)
    (setq count
      (+ count
         (mcp:apply-attribute-values
           (mcp:attribute-insert (caar pair) (cdr pair))
           (cadar pair))))
  )
  (mcp:obj (list (cons "inserts" (length updates)) (cons "attributes" count)))
)

(defun mcp:set-attributes (updates)
  (mcp:edit 'mcp:set-attributes-now (list updates))
)

;; ---- Create ----

(defun mcp:layout-name (layout / match)
  (if layout
    (progn
      (foreach name (cons "Model" (layoutlist))
        (if (mcp:same-name-p name layout) (setq match name))
      )
      (cond (match) ((mcp:fail (strcat "Layout " layout " does not exist."))))
    )
    "Model"
  )
)

(defun mcp:space-groups (layout)
  (list (cons 67 (if (= layout "Model") 0 1)) (cons 410 layout))
)

(defun mcp:style-groups (style)
  (if style
    (if (tblsearch "STYLE" style)
      (list (cons 7 style))
      (mcp:fail (strcat "Text style " style " does not exist in this drawing."))
    )
  )
)

(defun mcp:entmake-on (kind subclass layer layout groups / entity)
  (setq entity
    (entmakex
      (append
        (list (cons 0 kind) '(100 . "AcDbEntity"))
        (mcp:space-groups layout)
        (list (cons 8 layer) (cons 100 subclass))
        groups
      )
    )
  )
  (if (null entity) (mcp:fail (strcat "BricsCAD refused to create a " kind ".")))
  entity
)

(defun mcp:make-line (layer layout start end)
  (mcp:entmake-on "LINE" "AcDbLine" layer layout (list (cons 10 start) (cons 11 end)))
)

(defun mcp:polyline-groups (vertices bulges / out index)
  (setq index 0)
  (foreach vertex vertices
    (setq out (cons (cons 10 vertex) out))
    (if bulges (setq out (cons (cons 42 (nth index bulges)) out)))
    (setq index (1+ index))
  )
  (reverse out)
)

(defun mcp:make-polyline (layer layout vertices bulges closed elevation)
  (mcp:entmake-on "LWPOLYLINE" "AcDbPolyline" layer layout
    (append
      (list (cons 90 (length vertices)) (cons 70 (if closed 1 0)) (cons 38 elevation))
      (mcp:polyline-groups vertices bulges)
    )
  )
)

(defun mcp:make-circle (layer layout center radius)
  (mcp:entmake-on "CIRCLE" "AcDbCircle" layer layout (list (cons 10 center) (cons 40 radius)))
)

(defun mcp:make-arc (layer layout center radius start-angle end-angle)
  (mcp:entmake-on "ARC" "AcDbCircle" layer layout
    (list (cons 10 center) (cons 40 radius) '(100 . "AcDbArc") (cons 50 start-angle) (cons 51 end-angle))
  )
)

(defun mcp:make-text (layer layout position text height rotation style)
  (mcp:entmake-on "TEXT" "AcDbText" layer layout
    (append
      (list (cons 10 position) (cons 40 height) (cons 1 text) (cons 50 rotation))
      (mcp:style-groups style)
    )
  )
)

(defun mcp:make-mtext (layer layout position text height width style)
  (mcp:entmake-on "MTEXT" "AcDbMText" layer layout
    (append
      (list (cons 10 position) (cons 40 height) (cons 41 width) (cons 1 text))
      (mcp:style-groups style)
    )
  )
)

;; Objects made through a layout's block land on that layout, whichever tab is current.
(defun mcp:space-object (layout)
  (vla-get-block (vla-item (vla-get-layouts (mcp:active-document)) layout))
)

(defun mcp:finish-object (object layer)
  (vla-put-layer object layer)
  (vlax-vla-object->ename object)
)

(defun mcp:make-dimension (layer layout kind start end line-point rotation / space)
  (setq space (mcp:space-object layout))
  (mcp:finish-object
    (if (= kind "aligned")
      (vla-adddimaligned space (vlax-3d-point start) (vlax-3d-point end) (vlax-3d-point line-point))
      (vla-adddimrotated space (vlax-3d-point start) (vlax-3d-point end) (vlax-3d-point line-point) rotation)
    )
    layer
  )
)

;; The boundary exists only to compute the hatch. A non-associative hatch survives its erasure.
(defun mcp:make-hatch (layer layout points pattern scale angle / boundary hatch)
  (if (mcp:layer-locked-p layer)  ; entdel could not remove the boundary from a locked layer
    (mcp:fail (strcat "Layer " layer " is locked. Unlock it with bricscad_set_layer."))
  )
  (setq boundary (mcp:make-polyline layer layout points nil T 0.0)
        hatch (vl-catch-all-apply 'vla-addhatch (list (mcp:space-object layout) 1 pattern :vlax-false)))
  (if (vl-catch-all-error-p hatch)
    (mcp:fail (strcat "Hatch pattern " pattern " was not found."))
  )
  (vla-put-patternscale hatch scale)
  (vla-put-patternangle hatch angle)
  (vla-appendouterloop hatch
    (vlax-safearray-fill
      (vlax-make-safearray vlax-vbobject '(0 . 0))
      (list (vlax-ename->vla-object boundary))
    )
  )
  (vla-evaluate hatch)
  ;; BricsCAD V25 accepts the loop but keeps none, which leaves an empty hatch.
  (if (= (vla-get-numberofloops hatch) 0)
    (progn
      (vla-delete hatch)
      (setq hatch (mcp:command-hatch boundary layout pattern scale angle))
    )
  )
  (entdel boundary)
  (mcp:finish-object hatch layer)
)

;; -HATCH works only in the current space. HPASSOC 0 keeps it from tying itself to the
;; boundary, which is erased next. A solid fill asks no scale or angle; the angle is degrees.
(defun mcp:command-hatch (boundary layout pattern scale angle / associate last made)
  (if (not (mcp:same-name-p layout (getvar "CTAB")))
    (mcp:fail (strcat "On this BricsCAD a hatch goes only on the current layout, " (getvar "CTAB") "."))
  )
  (setq associate (getvar "HPASSOC")
        last (entlast))
  (setvar "HPASSOC" 0)
  (command "_.-HATCH" "_P" pattern)
  (if (/= (strcase pattern) "SOLID") (command scale (* angle (/ 180.0 pi))))
  (command "_S" boundary "" "")
  (mcp:cancel-command)
  (setvar "HPASSOC" associate)
  (setq made (mcp:entities-after last))
  (if (or (/= (length made) 1) (/= (mcp:group 0 (entget (car made))) "HATCH")
          (= (vla-get-numberofloops (vlax-ename->vla-object (car made))) 0))
    (mcp:fail "BricsCAD could not make the hatch.")
  )
  (vlax-ename->vla-object (car made))
)

(defun mcp:make-insert (layer layout block position scale rotation attributes / object)
  (if (not (tblsearch "BLOCK" block))
    (mcp:fail (strcat "Block " block " does not exist in this drawing."))
  )
  (setq object
    (vla-insertblock (mcp:space-object layout) (vlax-3d-point position) block scale scale scale rotation))
  (if attributes (mcp:apply-attribute-values object attributes))
  (mcp:finish-object object layer)
)

;; item is (kind layer arguments...), and kind names the mcp:make- function that draws it.
(defun mcp:make (item layout)
  (apply
    (read (strcat "mcp:make-" (car item)))
    (append (list (mcp:require-layer (cadr item)) layout) (cddr item))
  )
)

(defun mcp:create-entities-now (layout items / name created)
  (setq name (mcp:layout-name layout))
  (setq created (mapcar (function (lambda (item) (mcp:make item name))) items))
  (mcp:obj
    (list
      (cons "created" (mcp:arr (mapcar 'mcp:entity-item created)))
      (cons "count" (length created))
    )
  )
)

(defun mcp:create-entities (layout items)
  (mcp:edit 'mcp:create-entities-now (list layout items))
)

;; ---- Save ----

(defun mcp:other-open-paths (/ active out)
  (setq active (mcp:active-document))
  (vlax-for document (mcp:documents)
    (if (not (equal document active))
      (setq out (cons (vla-get-fullname document) out))
    )
  )
  out
)

(defun mcp:save-state ()
  (mcp:obj
    (list
      (cons "path" (strcat (getvar "DWGPREFIX") (getvar "DWGNAME")))
      (cons "titled" (getvar "DWGTITLED"))
      (cons "read_only" (mcp:bool (vla-get-readonly (mcp:active-document))))
      (cons "other_open" (mcp:arr (mcp:other-open-paths)))
    )
  )
)

;; Only an existing target makes _.SAVEAS ask. A folder that is missing makes it do nothing and
;; say nothing, so the new name is checked. The name, not the path: BricsCAD may resolve links.
(defun mcp:save-as (path overwrite)
  (command "_.SAVEAS" "" path)
  (if (> (getvar "CMDACTIVE") 0)
    (if overwrite
      (command "_Y")
      (progn
        (mcp:cancel-command)
        (mcp:fail (strcat path " already exists."))
      )
    )
  )
  (if (not (and (findfile path)
                (mcp:same-name-p (getvar "DWGNAME")
                                 (strcat (vl-filename-base path) (vl-filename-extension path)))))
    (mcp:fail (strcat "BricsCAD did not save to " path "."))
  )
  (mcp:drawing-info)
)

(defun mcp:qsave ()
  (command "_.QSAVE")
  (if (= (vla-get-saved (mcp:active-document)) :vlax-false)
    (mcp:fail "BricsCAD did not save the drawing.")
  )
  (mcp:drawing-info)
)
