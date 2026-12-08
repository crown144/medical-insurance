export type IntermediateAtom = {
  capability_id?: string;
  id?: string;
  normalized_constraint?: string;
};

export type ExecutionExplanation = {
  atomicId: string;
  description: string;
  title: string;
};

export type ConstraintRelation = {
  description: string;
  sourceIds: string[];
  targetId: string;
};

const EXECUTION_SPECIFICATIONS = {
  secondLine: {
    title: 'Second-line use',
    description: 'Identify the first-line medication set for the indication in this rule. Compare documented use of those medications with the first use of the audited treatment. Prior use supports second-line status; use only after that date does not. If the relevant dates cannot be established, the evidence is insufficient. This check does not infer first-line treatment failure.',
  },
  treatmentNaive: {
    title: 'Treatment-naive',
    description: 'Use the prior-treatment medication set defined by this rule. Review treatment history before the audited treatment began. Explicit prior exposure means the patient is not treatment-naive; explicit evidence of no prior exposure supports treatment-naive status. Missing medication history alone does not establish treatment-naive status.',
  },
} as const;

const atomText = (atom: IntermediateAtom) =>
  String(atom.normalized_constraint || '').toLowerCase();

const isSecondLine = (atom: IntermediateAtom) =>
  atom.capability_id === 'prior_first_line_ppi_exposure' ||
  /first[- ]line ppi|second[- ]line|prior ppi|previous ppi|一线.*ppi|二线用药/i.test(atomText(atom));

const isTreatmentNaive = (atom: IntermediateAtom) =>
  (atom.capability_id === 'clinical_text_semantic_assessment' &&
    /naive|初治/i.test(atomText(atom))) ||
  /treatment[- ]naive|nucleoside[- ]naive|nucleos\(t\)ide[- ]naive|核苷.*初治/i.test(atomText(atom));

export function resolveExecutionExplanations(
  atoms: IntermediateAtom[],
): ExecutionExplanation[] {
  return atoms.flatMap((atom) => {
    const specification = isSecondLine(atom)
      ? EXECUTION_SPECIFICATIONS.secondLine
      : isTreatmentNaive(atom)
        ? EXECUTION_SPECIFICATIONS.treatmentNaive
        : null;
    return specification && atom.id
      ? [{ atomicId: atom.id, ...specification }]
      : [];
  });
}

export function resolveConstraintRelation(
  ruleName: string,
  atoms: IntermediateAtom[],
): ConstraintRelation | null {
  if (!/ilaprazole|艾普拉唑/i.test(ruleName)) return null;

  const duodenalUlcer = atoms.find((atom) => /duodenal ulcer|十二指肠溃疡/i.test(atomText(atom)));
  const refluxEsophagitis = atoms.find((atom) => /reflux (?:o?esophagitis)|反流性食管炎/i.test(atomText(atom)));
  const secondLine = atoms.find(isSecondLine);
  if (!duodenalUlcer?.id || !refluxEsophagitis?.id || !secondLine?.id) return null;

  return {
    sourceIds: [duodenalUlcer.id, refluxEsophagitis.id],
    targetId: secondLine.id,
    description: 'The indication (duodenal ulcer or reflux esophagitis) determines which first-line medications are relevant. Use that indication-specific medication set when assessing prior treatment for second-line use.',
  };
}
