;; Sheets: layouts, viewports, page setups, xrefs and drawing properties.
;; Relies on read.lsp, edit.lsp and construct.lsp. Commands that stop at a prompt on bad input
;; (LAYOUT, -XREF, -PSETUPIN) are cancelled and their result checked, never assumed.

;; ---- Layouts ----

(defun mcp:find-layout (name / match)
  (foreach item (layoutlist)
    (if (mcp:same-name-p item name) (setq match item))
  )
  match
)

(defun mcp:require-sheet (name / found)
  (setq found (mcp:find-layout name))
  (if (null found) (mcp:fail (strcat "There is no sheet named " name ".")))
  found
)

(defun mcp:layout-state ()
  (mcp:obj (list (cons "layouts" (mcp:arr (layoutlist))) (cons "current" (getvar "CTAB"))))
)

(defun mcp:refuse-taken-layout (name)
  (if (or (mcp:same-name-p name "Model") (mcp:find-layout name))
    (mcp:fail (strcat "A layout named " name " already exists."))
  )
)

(defun mcp:layout-action-now (action name new-name / found)
  (cond
    ((= action "create")
     (mcp:refuse-taken-layout name)
     (command "_.LAYOUT" "_New" name))
    ((= action "copy")
     (setq found (mcp:require-sheet name))
     (mcp:refuse-taken-layout new-name)
     (command "_.LAYOUT" "_Copy" found new-name))
    ((= action "rename")
     (setq found (mcp:require-sheet name))
     (if (not (mcp:same-name-p found new-name)) (mcp:refuse-taken-layout new-name))
     (command "_.LAYOUT" "_Rename" found new-name))
    ((= action "delete")
     (setq found (mcp:require-sheet name))
     (if (= (length (layoutlist)) 1) (mcp:fail "A drawing keeps at least one sheet."))
     (if (mcp:same-name-p found (getvar "CTAB")) (setvar "CTAB" "Model"))
     (command "_.LAYOUT" "_Delete" found))
    ((= action "activate")
     (setvar "CTAB" (if (mcp:same-name-p name "Model") "Model" (mcp:require-sheet name))))
  )
  (mcp:cancel-command)
  (cond
    ((and (member action '("create")) (not (mcp:find-layout name)))
     (mcp:fail (strcat "BricsCAD did not create sheet " name ".")))
    ((and (member action '("copy" "rename")) (not (mcp:find-layout new-name)))
     (mcp:fail (strcat "BricsCAD did not " action " sheet " name ".")))
    ((and (= action "delete") (mcp:find-layout name))
     (mcp:fail (strcat "BricsCAD did not delete sheet " name ".")))
  )
  (mcp:layout-state)
)

(defun mcp:layout-action (action name new-name)
  (mcp:edit 'mcp:layout-action-now (list action name new-name))
)

;; ---- Viewports ----

;; The first viewport on a sheet (number 1) is the sheet itself and is left out.
(defun mcp:viewport-item (entity / data object target center)
  (setq data (entget entity)
        object (vlax-ename->vla-object entity)
        target (mcp:group 17 data)
        center (mcp:group 12 data))
  (mcp:obj
    (list
      (cons "handle" (mcp:group 5 data))
      (cons "layout" (mcp:layout-of data))
      (cons "layer" (mcp:group 8 data))
      (cons "center" (mcp:group 10 data))
      (cons "width" (mcp:group 40 data))
      (cons "height" (mcp:group 41 data))
      (cons "view_center" (list (+ (car target) (car center)) (+ (cadr target) (cadr center))))
      (cons "scale" (if (> (mcp:group 45 data) 0) (/ (mcp:group 41 data) (mcp:group 45 data))))
      (cons "locked" (mcp:bool (= (vla-get-displaylocked object) :vlax-true)))
      (cons "on" (mcp:bool (= (vla-get-viewporton object) :vlax-true)))
    )
  )
)

(defun mcp:list-viewports (layout / entities out)
  (setq entities
    (if layout
      (mcp:sheet-viewports (mcp:require-sheet layout))
      (mcp:selection-list (ssget "_X" '((0 . "VIEWPORT"))))
    )
  )
  (foreach entity entities
    (if (/= (mcp:group 69 (entget entity)) 1)
      (setq out (cons (mcp:viewport-item entity) out))
    )
  )
  (mcp:obj (list (cons "items" (mcp:arr (reverse out)))))
)

(defun mcp:viewport-target (handle / entity)
  (setq entity (mcp:edit-target handle))
  (if (or (/= (mcp:group 0 (entget entity)) "VIEWPORT") (= (mcp:group 69 (entget entity)) 1))
    (mcp:fail (strcat handle " is not a viewport on a sheet."))
  )
  entity
)

;; The model point at the middle is the target plus the view center, which is relative to it.
;; Only the target is set, and the view center goes to zero, so either way of storing it works.
(defun mcp:set-viewport-view (entity view-center scale / object data)
  (setq object (vlax-ename->vla-object entity))
  (if scale (vla-put-customscale object scale))
  (if view-center
    (progn
      (vla-put-target object (vlax-3d-point (list (car view-center) (cadr view-center) 0.0)))
      (setq data (entget entity))
      (if (not (equal (mcp:group 12 data) '(0.0 0.0 0.0) 1e-12))
        (entmod (subst '(12 0.0 0.0 0.0) (assoc 12 data) data))
      )
    )
  )
)

(defun mcp:sheet-viewports (name)
  (mcp:selection-list (ssget "_X" (list '(0 . "VIEWPORT") (cons 410 (mcp:wild-literal name)))))
)

;; A sheet that was never current has no viewport of its own yet, and a viewport added there
;; would take number 1, the number of the sheet's own. Making it current once gives it its own
;; viewport and a default one, which is erased.
(defun mcp:initialize-sheet (name / current)
  (if (null (mcp:sheet-viewports name))
    (progn
      (setq current (getvar "CTAB"))
      (setvar "CTAB" name)
      (setvar "CTAB" current)
      (foreach entity (mcp:sheet-viewports name)
        (if (/= (mcp:group 69 (entget entity)) 1) (entdel entity))
      )
    )
  )
)

(defun mcp:add-viewport-now (layout center width height view-center scale layer locked / found object entity)
  (setq found (mcp:require-sheet layout))
  (mcp:initialize-sheet found)
  (if layer (mcp:require-layer layer))
  (setq object (vla-addpviewport (mcp:space-object found) (vlax-3d-point center) width height)
        entity (vlax-vla-object->ename object))
  (vla-put-viewporton object :vlax-true)
  (mcp:set-viewport-view entity view-center scale)
  (if layer (vla-put-layer object layer))
  (vla-put-displaylocked object (if locked :vlax-true :vlax-false))
  (mcp:viewport-item entity)
)

(defun mcp:add-viewport (layout center width height view-center scale layer locked)
  (mcp:edit 'mcp:add-viewport-now (list layout center width height view-center scale layer locked))
)

;; locked is nil to leave it, 0 or 1.
(defun mcp:set-viewport-now (handle view-center scale locked / entity object)
  (setq entity (mcp:viewport-target handle)
        object (vlax-ename->vla-object entity))
  (mcp:set-viewport-view entity view-center scale)
  (if locked (vla-put-displaylocked object (mcp:switch-value locked)))
  (mcp:viewport-item entity)
)

(defun mcp:set-viewport (handle view-center scale locked)
  (mcp:edit 'mcp:set-viewport-now (list handle view-center scale locked))
)

;; ---- Page setups ----

(defun mcp:page-setup-names ()
  (mapcar 'cdr (vl-remove-if-not '(lambda (pair) (= (car pair) 3)) (dictsearch (namedobjdict) "ACAD_PLOTSETTINGS")))
)

(defun mcp:page-setups ()
  (mcp:obj (list (cons "page_setups" (mcp:arr (mcp:page-setup-names)))))
)

(defun mcp:page-setup (name / match)
  (foreach item (mcp:page-setup-names)
    (if (mcp:same-name-p item name) (setq match item))
  )
  (if (null match) (mcp:fail (strcat "There is no page setup named " name ".")))
  (vla-item (vla-get-plotconfigurations (mcp:active-document)) match)
)

;; layouts nil means every sheet.
(defun mcp:apply-page-setup-now (name layouts / setup sheets)
  (setq setup (mcp:page-setup name)
        sheets (if layouts (mapcar 'mcp:require-sheet layouts) (layoutlist)))
  (foreach sheet sheets
    (vla-copyfrom (vla-item (vla-get-layouts (mcp:active-document)) sheet) setup)
  )
  (mcp:obj (list (cons "page_setup" (vla-get-name setup)) (cons "applied_to" (mcp:arr sheets))))
)

(defun mcp:apply-page-setup (name layouts)
  (mcp:edit 'mcp:apply-page-setup-now (list name layouts))
)

;; -PSETUPIN asks whether to replace a page setup of the same name.
(defun mcp:import-page-setup-now (path name replace / existed)
  (setq existed (vl-some '(lambda (item) (mcp:same-name-p item name)) (mcp:page-setup-names)))
  (if (and existed (not replace))
    (mcp:fail (strcat "Page setup " name " already exists. Pass replace=true to replace it."))
  )
  (command "_.-PSETUPIN" path name)
  (if (> (getvar "CMDACTIVE") 0) (command "_Y"))
  (mcp:cancel-command)
  (if (not (vl-some '(lambda (item) (mcp:same-name-p item name)) (mcp:page-setup-names)))
    (mcp:fail (strcat "BricsCAD did not import page setup " name " from " path "."))
  )
  (mcp:page-setups)
)

(defun mcp:import-page-setup (path name replace)
  (mcp:edit 'mcp:import-page-setup-now (list path name replace))
)

;; ---- Xrefs ----

(defun mcp:xref-record (name / record)
  (setq record (tblsearch "BLOCK" name))
  (if (or (null record) (= (logand (mcp:group 70 record) 4) 0))
    (mcp:fail (strcat "There is no xref named " name "."))
  )
  record
)

(defun mcp:same-path-p (first second)
  (= (strcase (vl-string-translate "\\" "/" first)) (strcase (vl-string-translate "\\" "/" second)))
)

(defun mcp:attach-xref (option path point scale rotation / name record last made)
  (setq name (vl-filename-base path)
        record (tblsearch "BLOCK" name))
  (if (and record (not (and (/= (logand (mcp:group 70 record) 4) 0) (mcp:same-path-p (mcp:group 1 record) path))))
    (mcp:fail (strcat "This drawing already has a block or xref named " name ". Rename it first."))
  )
  (setq last (entlast))
  (command "_.-XREF" option path point scale scale rotation)
  (mcp:cancel-command)
  (setq made (mcp:entities-after last))
  (if (or (/= (length made) 1) (/= (mcp:group 0 (entget (car made))) "INSERT"))
    (mcp:fail (strcat "BricsCAD did not attach " path "."))
  )
  (mcp:obj (list (cons "xref" (mcp:xref-item (tblsearch "BLOCK" name))) (cons "insert" (mcp:handle (car made)))))
)

(defun mcp:xref-action-now (action name path point scale rotation / record)
  (if (member action '("attach" "overlay"))
    (mcp:attach-xref (if (= action "attach") "_A" "_O") path point scale rotation)
    (progn
      (setq name (mcp:group 2 (mcp:xref-record name)))
      (cond
        ((= action "detach") (command "_.-XREF" "_D" name))
        ((= action "reload") (command "_.-XREF" "_R" name))
        ((= action "unload") (command "_.-XREF" "_U" name))
        ((= action "bind") (command "_.-XREF" "_B" name))
        ((= action "repath") (command "_.-XREF" "_P" name path))
      )
      (mcp:cancel-command)
      (setq record (tblsearch "BLOCK" name))
      (cond
        ((and (= action "detach") record) (mcp:fail (strcat "BricsCAD did not detach " name ".")))
        ((and (= action "bind") (/= (logand (mcp:group 70 record) 4) 0)) (mcp:fail (strcat "BricsCAD did not bind " name ".")))
        ((and (= action "repath") (not (mcp:same-path-p (mcp:group 1 record) path)))
         (mcp:fail (strcat "BricsCAD did not repath " name ".")))
        ((and (= action "reload") (= (logand (mcp:group 70 record) 32) 0))
         (mcp:fail (strcat "BricsCAD could not load " name " from " (mcp:group 1 record) ".")))
      )
      (mcp:obj
        (list
          (cons "action" action)
          (cons "xref" (if (and record (/= (logand (mcp:group 70 record) 4) 0)) (mcp:xref-item record)))
        )
      )
    )
  )
)

(defun mcp:xref-action (action name path point scale rotation)
  (mcp:edit 'mcp:with-sysvars
    (list *mcp-command-settings* 'mcp:xref-action-now (list action name path point scale rotation)))
)

;; ---- Drawing properties ----

;; Reading SummaryInfo, even only the object, ends BricsCAD V25.
(defun mcp:summary ()
  (if (< (atoi (getvar "_VERNUM")) 26)
    (mcp:fail "Drawing properties need BricsCAD V26 or later. Reading them ends V25.")
  )
  (vla-get-summaryinfo (mcp:active-document))
)

(defun mcp:custom-properties (info / index key value out)
  (setq index 0)
  (repeat (vla-numcustominfo info)
    (vla-getcustombyindex info index 'key 'value)
    (setq out (cons (cons key value) out)
          index (1+ index))
  )
  (reverse out)
)

(defun mcp:drawing-properties (/ info)
  (setq info (mcp:summary))
  (mcp:obj
    (list
      (cons "title" (vla-get-title info))
      (cons "subject" (vla-get-subject info))
      (cons "author" (vla-get-author info))
      (cons "keywords" (vla-get-keywords info))
      (cons "comments" (vla-get-comments info))
      (cons "custom" (mcp:obj (mcp:custom-properties info)))
    )
  )
)

;; fields is a list of (name value) for the standard fields; custom a list of (key value), where
;; a nil value removes the key.
(defun mcp:set-drawing-properties-now (fields custom / info)
  (setq info (mcp:summary))
  (foreach field fields (vlax-put info (read (car field)) (cadr field)))
  (foreach pair custom
    (cond
      ((assoc (car pair) (mcp:custom-properties info))
       (if (cadr pair)
         (vla-setcustombykey info (car pair) (cadr pair))
         (vla-removecustombykey info (car pair))))
      ((cadr pair) (vla-addcustominfo info (car pair) (cadr pair)))
    )
  )
  (mcp:drawing-properties)
)

(defun mcp:set-drawing-properties (fields custom)
  (mcp:edit 'mcp:set-drawing-properties-now (list fields custom))
)
