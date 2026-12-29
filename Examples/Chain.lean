theorem stepOne (P : Prop) (h : P) : P := by
  exact h

theorem stepTwo (P Q : Prop) (h : P) (f : P → Q) : Q := by
  exact f (stepOne P h)

theorem stepThree (P Q R : Prop) (h : P) (f : P → Q) (g : Q → R) : R := by
  exact g (stepTwo P Q h f)
