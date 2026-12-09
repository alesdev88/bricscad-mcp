;; Copy, mirror, array, offset, trim, extend and fillet. Relies on read.lsp and edit.lsp.
;; On macOS the COM objects have no Offset, ArrayRectangular or ArrayPolar method, so offset,
;; trim, extend and fillet run BricsCAD's own commands, and arrays are made of copies.

;; ---- Shared ----

;; Runs worker with system variables set, and puts them back whatever happens.
(defun mcp:with-sysvars (settings worker args / saved result)
  (setq saved (mapcar '(lambda (pair) (cons (car pair) (getvar (car pair)))) settings))
  (foreach pair settings (setvar (car pair) (cdr pair)))
  (setq result (vl-catch-all-apply worker args))
  (mcp:cancel-command)
  (foreach pair saved (setvar (car pair) (cdr pair)))
  (if (vl-catch-all-error-p result)
    (mcp:fail (cond (*mcp-pending-error*) ((vl-catch-all-error-message result))))
  )
  result
)

;; Commands take picked points, which running object snaps would move.
(setq *mcp-command-settings* (list (cons "OSMODE" 0)))

(defun mcp:handle (entity) (mcp:group 5 (entget entity)))

;; An entity used only as a boundary may sit on a locked layer: it is not changed.
(defun mcp:existing-entity (handle / entity)
  (setq entity (vl-catch-all-apply 'handent (list handle)))
  (if (not (and (= (type entity) 'ENAME) (entget entity)))
    (mcp:fail (strcat "No entity has the handle " handle "."))
  )
  entity
)

;; Top-level entities made after `last`, without attributes and polyline vertices.
(defun mcp:entities-after (last / entity out)
  (setq entity (if last (entnext last) (entnext)))
  (while entity
    (if (not (member (mcp:group 0 (entget entity)) '("ATTRIB" "VERTEX" "SEQEND")))
      (setq out (cons entity out))
    )
    (setq entity (entnext entity))
  )
  (reverse out)
)

;; The point on the entity closest to `point`. A command given exactly this point picks
;; this entity and this part of it, whatever the zoom.
(defun mcp:curve-point (entity point / near)
  (setq near (vl-catch-all-apply 'vlax-curve-getclosestpointto (list entity point)))
  (if (vl-catch-all-error-p near)
    (mcp:fail
      (strcat (mcp:handle entity) " is a " (mcp:group 0 (entget entity))
              ". Only lines, arcs, circles, polylines, ellipses and splines can be picked."))
  )
  near
)

;; ---- Copy and array ----

(defun mcp:copy-each (targets / out)
  (foreach entity targets
    (setq out (cons (vla-copy (vlax-ename->vla-object entity)) out))
  )
  (reverse out)
)

(defun mcp:object-handles (objects) (mcp:arr (mapcar 'vla-get-handle objects)))

;; One copy of all the targets per displacement.
(defun mcp:copy-entities-now (handles displacements / targets copies out)
  (setq targets (mcp:edit-targets handles))
  (foreach displacement displacements
    (setq copies (mcp:copy-each targets))
    (foreach copy copies
      (vla-move copy (vlax-3d-point '(0.0 0.0 0.0)) (vlax-3d-point displacement))
    )
    (setq out (cons (mcp:object-handles copies) out))
  )
  (mcp:obj (list (cons "copies" (mcp:arr (reverse out)))))
)

(defun mcp:copy-entities (handles displacements)
  (mcp:edit 'mcp:copy-entities-now (list handles displacements))
)

;; The middle of the targets' combined bounding box.
(defun mcp:targets-center (targets / box low high)
  (foreach entity targets
    (if (setq box (mcp:bounding-box entity))
      (setq low (if low (mapcar 'min low (car box)) (car box))
            high (if high (mapcar 'max high (cadr box)) (cadr box)))
    )
  )
  (if (null low) (mcp:fail "These entities have no extent, so they cannot be arrayed without rotating."))
  (mapcar '(lambda (a b) (/ (+ a b) 2.0)) low high)
)

(defun mcp:rotate-point (point center angle)
  (polar center (+ (angle center point) angle) (distance (list (car center) (cadr center)) (list (car point) (cadr point))))
)

;; One copy of all the targets per angle, turned about center, or only carried round it.
(defun mcp:polar-copies-now (handles center angles rotate-items / targets reference copies out)
  (setq targets (mcp:edit-targets handles))
  (if (not rotate-items) (setq reference (mcp:targets-center targets)))
  (foreach turn angles
    (setq copies (mcp:copy-each targets))
    (foreach copy copies
      (if rotate-items
        (vla-rotate copy (vlax-3d-point center) turn)
        (vla-move copy (vlax-3d-point reference)
                  (vlax-3d-point (mcp:rotate-point reference center turn)))
      )
    )
    (setq out (cons (mcp:object-handles copies) out))
  )
  (mcp:obj (list (cons "copies" (mcp:arr (reverse out)))))
)

(defun mcp:polar-copies (handles center angles rotate-items)
  (mcp:edit 'mcp:polar-copies-now (list handles center angles rotate-items))
)

;; ---- Mirror ----

(defun mcp:mirror-entities-now (handles first second keep-source / targets out)
  (setq targets (mcp:edit-targets handles))
  (foreach entity targets
    (setq out (cons (vla-mirror (vlax-ename->vla-object entity) (vlax-3d-point first) (vlax-3d-point second)) out))
  )
  (if (not keep-source)
    (foreach entity targets
      (if (null (entdel entity)) (mcp:fail "BricsCAD refused to erase an entity."))
    )
  )
  (mcp:obj (list (cons "mirrored" (mcp:object-handles (reverse out))) (cons "source_kept" (mcp:bool keep-source))))
)

;; MIRRTEXT 0 keeps text reading forwards.
(defun mcp:mirror-entities (handles first second keep-source mirror-text)
  (mcp:edit 'mcp:with-sysvars
    (list (list (cons "MIRRTEXT" (if mirror-text 1 0)))
          'mcp:mirror-entities-now (list handles first second keep-source)))
)

;; ---- Offset ----

;; item is (handle distance toward). OFFSET could erase its source under some settings.
(defun mcp:offset-one (item / entity last made)
  (setq entity (mcp:edit-target (car item))
        last (entlast))
  (command "_.OFFSET" (cadr item) entity (caddr item) "")
  (mcp:cancel-command)
  (if (null (entget entity)) (mcp:fail (strcat "BricsCAD erased " (car item) " while offsetting it.")))
  (setq made (mcp:entities-after last))
  (if (null made)
    (mcp:fail
      (strcat "BricsCAD could not offset " (car item) " (" (mcp:group 0 (entget entity))
              ") by " (rtos (cadr item) 2 6) " towards that point."))
  )
  (mcp:arr (mapcar 'mcp:handle made))
)

(defun mcp:offset-entities-now (items)
  (mcp:obj (list (cons "offsets" (mcp:arr (mapcar 'mcp:offset-one items)))))
)

(defun mcp:offset-entities (items)
  (mcp:edit 'mcp:with-sysvars
    (list (cons (cons "OFFSETDIST" 1.0) *mcp-command-settings*) 'mcp:offset-entities-now (list items)))
)

;; ---- Trim and extend ----

(defun mcp:pick-result (handle entity before made)
  (mcp:obj
    (list
      (cons "handle" handle)
      (cons "result" (cond ((null (entget entity)) "erased") ((equal before (entget entity)) "unchanged") ("changed")))
      (cons "created" (mcp:arr (mapcar 'mcp:handle made)))
    )
  )
)

;; pick is (handle point). An empty edge list makes every entity an edge.
(defun mcp:trim-one (command-name edges pick / entity point before last made)
  (setq entity (mcp:edit-target (car pick))
        point (mcp:curve-point entity (cadr pick))
        before (entget entity)
        last (entlast))
  (command command-name)
  (foreach edge edges (command edge))
  (command "" (list entity point) "")
  (mcp:cancel-command)
  (setq made (mcp:entities-after last))
  (if (and (null made) (equal before (entget entity)))
    (mcp:fail
      (strcat "Nothing to " (if (= command-name "_.TRIM") "trim" "extend") " on " (car pick)
              " at that point: no edge " (if (= command-name "_.TRIM") "crosses it" "lies ahead of it") "."))
  )
  (mcp:pick-result (car pick) entity before made)
)

(defun mcp:trim-entities-now (command-name edges picks / edge-entities)
  (setq edge-entities (mapcar 'mcp:existing-entity edges))
  (mcp:obj
    (list
      (cons "picks"
        (mcp:arr (mapcar '(lambda (pick) (mcp:trim-one command-name edge-entities pick)) picks)))
    )
  )
)

(defun mcp:trim-entities (edges picks extend)
  (mcp:edit 'mcp:with-sysvars
    (list *mcp-command-settings* 'mcp:trim-entities-now
          (list (if extend "_.EXTEND" "_.TRIM") edges picks)))
)

;; ---- Fillet ----

(defun mcp:fillet-now (first second / a b before-a before-b last made)
  (setq a (mcp:edit-target (car first))
        b (mcp:edit-target (car second))
        before-a (entget a)
        before-b (entget b)
        last (entlast))
  (command "_.FILLET" (list a (mcp:curve-point a (cadr first))) (list b (mcp:curve-point b (cadr second))))
  (mcp:cancel-command)
  (setq made (mcp:entities-after last))
  (if (and (null made) (equal before-a (entget a)) (equal before-b (entget b)))
    (mcp:fail (strcat "BricsCAD could not fillet " (car first) " and " (car second) "."))
  )
  (mcp:obj
    (list
      (cons "first" (mcp:pick-result (car first) a before-a nil))
      (cons "second" (mcp:pick-result (car second) b before-b nil))
      (cons "created" (mcp:arr (mapcar 'mcp:handle made)))
    )
  )
)

;; TRIMMODE 1 trims or extends both entities to the fillet.
(defun mcp:fillet-entities (first second radius)
  (mcp:edit 'mcp:with-sysvars
    (list (append (list (cons "FILLETRAD" radius) (cons "TRIMMODE" 1)) *mcp-command-settings*)
          'mcp:fillet-now (list first second)))
)

;; ---- Replace text ----

;; Like mcp:edit-target, but an attribute is allowed. It and its insert must be unlocked.
(defun mcp:text-target (handle / entity data)
  (setq entity (mcp:existing-entity handle)
        data (entget entity))
  (if (mcp:layer-locked-p (mcp:group 8 data))
    (mcp:fail (strcat "Layer " (mcp:group 8 data) " is locked. Unlock it with bricscad_set_layer."))
  )
  (if (= (mcp:group 0 data) "ATTRIB") (mcp:edit-target (mcp:handle (mcp:group 330 data))))
  entity
)

(defun mcp:stored-text (data)
  (cond
    ((= (mcp:group 0 data) "MULTILEADER") (mcp:multileader-text data))
    ((= (mcp:group 0 data) "ATTRIB") (mcp:group 1 data))
    ((mcp:text-of data))
  )
)

;; update is (handle row column before after); row and column are nil except for table cells.
;; The text must still read `before`, so nothing changed since it was searched.
(defun mcp:replace-texts-now (updates / entity object row column current)
  (foreach update updates
    (setq entity (mcp:text-target (car update))
          object (vlax-ename->vla-object entity)
          row (nth 1 update)
          column (nth 2 update)
          current (if row (vla-gettext object row column) (mcp:stored-text (entget entity))))
    (if (/= current (nth 3 update))
      (mcp:fail (strcat "The text of " (car update) " changed since it was searched. Run it again."))
    )
    (if row
      (vla-settext object row column (nth 4 update))
      (vla-put-textstring object (nth 4 update))
    )
  )
  (mcp:obj (list (cons "changed" (length updates))))
)

(defun mcp:replace-texts (updates)
  (mcp:edit 'mcp:replace-texts-now (list updates))
)
