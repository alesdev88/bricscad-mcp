;; Defining, exploding, renaming and purging, and dynamic block properties.
;; Relies on read.lsp, edit.lsp and construct.lsp.

;; ---- Define ----

;; -BLOCK stores the entities relative to the base point and erases them. OOPS brings
;; them back. When the name exists it first asks whether to redefine.
(defun mcp:define-block-now (name handles base keep redefine layer / targets selection layout insert existed)
  (setq existed (tblsearch "BLOCK" name))
  (if (and existed (not redefine))
    (mcp:fail (strcat "Block " name " already exists. Pass redefine=true to replace its contents."))
  )
  (if (and existed (/= (logand (mcp:group 70 existed) 4) 0))
    (mcp:fail (strcat name " is an xref and cannot be redefined."))
  )
  (setq targets (mcp:edit-targets handles)
        selection (ssadd))
  (foreach entity targets
    (setq layout (mcp:layout-of (entget entity)))
    (if (not (mcp:same-name-p layout (getvar "CTAB")))
      (mcp:fail (strcat (mcp:handle entity) " is on " layout ". A block is made from the current layout, "
                        (getvar "CTAB") ", only."))
    )
    (ssadd entity selection)
  )
  (if layer (mcp:require-layer layer))
  (command "_.-BLOCK" name)
  (if existed (command "_Y"))
  (command base selection "")
  (mcp:cancel-command)
  (if (or (not (tblsearch "BLOCK" name)) (vl-some 'entget targets))
    (mcp:fail (strcat "BricsCAD could not make block " name "."))
  )
  (cond
    ((= keep "keep")
     (command "_.OOPS")
     (mcp:cancel-command))
    ((= keep "convert")
     (setq insert (vla-insertblock (mcp:space-object (getvar "CTAB")) (vlax-3d-point base) name 1.0 1.0 1.0 0.0))
     (vla-put-layer insert (cond (layer) ("0")))
     (setq insert (vla-get-handle insert)))
  )
  (mcp:obj
    (list
      (cons "block" name)
      (cons "redefined" (mcp:bool existed))
      (cons "entities" (length targets))
      (cons "insert" insert)
    )
  )
)

(defun mcp:define-block (name handles base keep redefine layer)
  (mcp:edit 'mcp:with-sysvars
    (list *mcp-command-settings* 'mcp:define-block-now (list name handles base keep redefine layer)))
)

;; ---- Explode ----

;; The EXPLODE command, one entity at a time. The COM Explode method returns an array that
;; crashes BricsCAD V25 when it becomes a list. An insert's attributes become attribute
;; definitions, as in BricsCAD's EXPLODE.
(defun mcp:explode-one (entity / handle kind last made)
  (setq handle (mcp:handle entity)
        kind (mcp:group 0 (entget entity))
        last (entlast))
  (command "_.EXPLODE" entity)
  (mcp:cancel-command)
  (setq made (mcp:entities-after last))
  (if (or (null made) (entget entity))
    (mcp:fail (strcat handle " (" kind ") cannot be exploded."))
  )
  (mapcar 'mcp:handle made)
)

(defun mcp:explode-entities-now (handles / targets)
  (setq targets (mcp:edit-targets handles))
  (mcp:obj
    (list
      (cons "exploded"
        (mcp:arr
          (mapcar
            '(lambda (handle entity)
               (mcp:obj (list (cons "handle" handle) (cons "into" (mcp:arr (mcp:explode-one entity))))))
            handles targets)))
    )
  )
)

(defun mcp:explode-entities (handles)
  (mcp:edit 'mcp:with-sysvars (list *mcp-command-settings* 'mcp:explode-entities-now (list handles)))
)

;; ---- Rename ----

(defun mcp:table-collection (table / document)
  (setq document (mcp:active-document))
  (cond
    ((= table "BLOCK") (vla-get-blocks document))
    ((= table "LAYER") (vla-get-layers document))
    ((= table "LTYPE") (vla-get-linetypes document))
    ((= table "STYLE") (vla-get-textstyles document))
    ((= table "DIMSTYLE") (vla-get-dimstyles document))
  )
)

(defun mcp:rename-now (table name new-name / record)
  (if (not (tblsearch table name)) (mcp:fail (strcat "There is no " name ".")))
  (if (and (tblsearch table new-name) (not (mcp:same-name-p name new-name)))
    (mcp:fail (strcat new-name " already exists."))
  )
  (setq record (vl-catch-all-apply 'vla-item (list (mcp:table-collection table) name)))
  (if (vl-catch-all-error-p record) (mcp:fail (strcat "There is no " name ".")))
  (setq record (vl-catch-all-apply 'vla-put-name (list record new-name)))
  (if (vl-catch-all-error-p record)
    (mcp:fail (strcat "BricsCAD refused to rename " name ": " (vl-catch-all-error-message record)))
  )
  (mcp:obj (list (cons "renamed" name) (cons "to" new-name)))
)

(defun mcp:rename (table name new-name)
  (mcp:edit 'mcp:rename-now (list table name new-name))
)

;; ---- Purge ----

(defun mcp:table-names (table)
  (mapcar '(lambda (record) (mcp:group 2 record)) (mcp:table-records table))
)

;; kinds is a list of (table purge-option). Runs -PURGE until nothing more goes, since a
;; block used only by another unused block goes only on the next pass.
(defun mcp:purge-pass (kinds pattern / before)
  (setq before (mapcar '(lambda (kind) (length (mcp:table-names (car kind)))) kinds))
  (foreach kind kinds
    (command "_.-PURGE" (cadr kind) pattern "_N")
    (mcp:cancel-command)
  )
  (not (equal before (mapcar '(lambda (kind) (length (mcp:table-names (car kind)))) kinds)))
)

(defun mcp:purge-now (kinds pattern / before passes)
  (setq before (mapcar '(lambda (kind) (cons (car kind) (mcp:table-names (car kind)))) kinds)
        passes 0)
  (while (and (< passes 10) (mcp:purge-pass kinds pattern))
    (setq passes (1+ passes))
  )
  (mcp:obj
    (mapcar
      '(lambda (old / now)
         (setq now (mcp:table-names (car old)))
         (cons (car old) (mcp:arr (vl-remove-if '(lambda (name) (member name now)) (cdr old)))))
      before)
  )
)

;; A dry run purges, notes what went and undoes it.
(defun mcp:purge (kinds pattern dry-run / result)
  (if dry-run
    (progn
      (command "_.UNDO" "_Mark")
      (setq result (vl-catch-all-apply 'mcp:purge-now (list kinds pattern)))
      (mcp:cancel-command)
      (command "_.UNDO" "_Back")
      (if (vl-catch-all-error-p result)
        (mcp:fail (cond (*mcp-pending-error*) ((vl-catch-all-error-message result))))
      )
      result
    )
    (mcp:edit 'mcp:purge-now (list kinds pattern))
  )
)

;; ---- Dynamic block properties ----

;; The properties come back as an array of objects. Turning such an array into a list crashed
;; BricsCAD V25 for attributes and for Explode, so V25 is refused before it is read.
(defun mcp:dynamic-properties (object / found)
  (if (= (vla-get-isdynamicblock object) :vlax-true)
    (progn
      (if (< (atoi (getvar "_VERNUM")) 26)
        (mcp:fail "Dynamic block properties need BricsCAD V26 or later. V25 can crash reading them.")
      )
      (setq found (vlax-invoke object 'GetDynamicBlockProperties))
    )
  )
  found
)

(defun mcp:property-value (value)
  (if (and (= (type value) 'LIST) (vl-every 'numberp value)) (mcp:arr value) value)
)

(defun mcp:property-item (property / allowed)
  (setq allowed (vl-catch-all-apply 'vlax-get (list property 'AllowedValues)))
  (mcp:obj
    (list
      (cons "name" (vla-get-propertyname property))
      (cons "value" (mcp:property-value (vlax-get property 'Value)))
      (cons "read_only" (mcp:bool (= (vla-get-readonly property) :vlax-true)))
      (cons "allowed_values"
        (mcp:arr (if (vl-catch-all-error-p allowed) nil (mapcar 'mcp:property-value allowed))))
      (cons "description" (vla-get-description property))
    )
  )
)

(defun mcp:insert-object (handle / entity)
  (setq entity (mcp:existing-entity handle))
  (if (/= (mcp:group 0 (entget entity)) "INSERT") (mcp:fail (strcat handle " is not a block insert.")))
  (vlax-ename->vla-object entity)
)

;; Properties that are only an origin or never shown are left out.
(defun mcp:block-properties (handle / object)
  (setq object (mcp:insert-object handle))
  (mcp:obj
    (list
      (cons "handle" handle)
      (cons "block" (vla-get-effectivename object))
      (cons "dynamic" (mcp:bool (= (vla-get-isdynamicblock object) :vlax-true)))
      (cons "properties"
        (mcp:arr
          (mapcar 'mcp:property-item
            (vl-remove-if
              '(lambda (property)
                 (or (= (vla-get-show property) :vlax-false) (= (strcase (vla-get-propertyname property)) "ORIGIN")))
              (mcp:dynamic-properties object)))))
    )
  )
)

;; A number goes in as the kind of number the property holds.
(defun mcp:coerce-property (current value)
  (cond
    ((and (= (type current) 'INT) (numberp value)) (fix value))
    ((and (= (type current) 'REAL) (numberp value)) (float value))
    (value)
  )
)

;; update is (handle ((name value) ...)).
(defun mcp:set-block-properties-now (updates / object properties property value count)
  (setq count 0)
  (foreach update updates
    (setq object (vlax-ename->vla-object (mcp:edit-target (car update)))
          properties (mcp:dynamic-properties object))
    (if (null properties) (mcp:fail (strcat (car update) " is not a dynamic block insert.")))
    (foreach pair (cadr update)
      (setq property (vl-some '(lambda (p) (if (mcp:same-name-p (vla-get-propertyname p) (car pair)) p)) properties))
      (if (null property)
        (mcp:fail (strcat "No property " (car pair) " on " (car update) ". It has: "
                          (mcp:join (mapcar 'vla-get-propertyname properties) ", ") "."))
      )
      (if (= (vla-get-readonly property) :vlax-true) (mcp:fail (strcat "Property " (car pair) " is read-only.")))
      (setq value (mcp:coerce-property (vlax-get property 'Value) (cadr pair)))
      (setq value (vl-catch-all-apply 'vlax-put (list property 'Value value)))
      (if (vl-catch-all-error-p value)
        (mcp:fail (strcat "BricsCAD refused " (car pair) " on " (car update) ": " (vl-catch-all-error-message value)))
      )
      (setq count (1+ count))
    )
  )
  (mcp:obj (list (cons "inserts" (length updates)) (cons "properties" count)))
)

(defun mcp:set-block-properties (updates)
  (mcp:edit 'mcp:set-block-properties-now (list updates))
)
