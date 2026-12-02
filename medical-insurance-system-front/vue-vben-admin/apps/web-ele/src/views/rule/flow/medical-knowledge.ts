export type MedicalKnowledgeSection = {
  label: string;
  tone?: 'default' | 'negative' | 'positive';
  values: string[];
};

export type MedicalKnowledgeEntry = {
  description: string;
  icdCodes?: Array<{ code: string; label: string }>;
  id: string;
  note?: string;
  sections?: MedicalKnowledgeSection[];
  shortLabel: string;
  subtitle: string;
  synonyms?: string[];
  title: string;
};

const KNOWLEDGE: Record<string, MedicalKnowledgeEntry> = {
  duodenalUlcer: {
    id: 'duodenal-ulcer',
    shortLabel: 'Duodenal ulcer',
    title: 'Duodenal ulcer',
    subtitle: '十二指肠溃疡',
    description: 'Diagnosis concept in the ilaprazole restriction rule.',
    icdCodes: [{ code: 'K26', label: 'Duodenal ulcer' }],
    synonyms: [
      'duodenal ulcer',
      'duodenal peptic ulcer',
      '十二指肠球部溃疡',
      '十二指肠消化性溃疡',
    ],
  },
  refluxEsophagitis: {
    id: 'reflux-esophagitis',
    shortLabel: 'Reflux esophagitis',
    title: 'Reflux esophagitis',
    subtitle: '反流性食管炎',
    description: 'Diagnosis concept in the ilaprazole restriction rule.',
    icdCodes: [
      {
        code: 'K21.0',
        label: 'Gastro-esophageal reflux disease with esophagitis',
      },
    ],
    synonyms: [
      'reflux esophagitis',
      'reflux oesophagitis',
      'GERD with esophagitis',
      '胃食管反流病伴食管炎',
      '反流性食道炎',
    ],
  },
  ppiFirstLine: {
    id: 'ppi-first-line-candidates',
    shortLabel: 'First-line PPI set',
    title: 'First-line PPI candidates',
    subtitle: '二线用药的一线 PPI 集合',
    description:
      'First-line PPI candidates associated with second-line ilaprazole use.',
    sections: [
      {
        label: 'PPI candidates',
        values: [
          'Omeprazole (奥美拉唑)',
          'Lansoprazole (兰索拉唑)',
          'Pantoprazole (泮托拉唑)',
          'Rabeprazole (雷贝拉唑)',
          'Esomeprazole (埃索美拉唑)',
        ],
      },
    ],
  },
  hyperphosphatemia: {
    id: 'hyperphosphatemia',
    shortLabel: 'Hyperphosphatemia',
    title: 'Hyperphosphatemia',
    subtitle: '高磷血症',
    description: 'Diagnosis concept in the calcium acetate restriction rule.',
    icdCodes: [{ code: 'E83.3', label: 'Disorders of phosphorus metabolism' }],
    synonyms: [
      'hyperphosphatemia',
      'hyperphosphataemia',
      'elevated serum phosphate',
      '高血磷',
      '血磷升高',
    ],
    note: 'E83.3 is a broader code for disorders of phosphorus metabolism and is associated here with hyperphosphatemia.',
  },
  chronicHbv: {
    id: 'chronic-hbv',
    shortLabel: 'Chronic HBV',
    title: 'Chronic hepatitis B / chronic HBV infection',
    subtitle: '慢性乙型肝炎 / 慢性 HBV 感染',
    description:
      'Disease concept in the entecavir oral solution restriction rule.',
    icdCodes: [
      { code: 'B18.1', label: 'Chronic viral hepatitis B without delta-agent' },
    ],
    synonyms: [
      'CHB',
      'chronic hepatitis B',
      'chronic HBV infection',
      '慢性乙肝',
      '慢性乙型病毒性肝炎',
      '慢性HBV感染',
    ],
  },
  compensatedLiverDisease: {
    id: 'compensated-liver-disease',
    shortLabel: 'Compensated liver disease',
    title: 'Compensated liver disease',
    subtitle: '代偿性肝病',
    description:
      'Clinical status concept in the pediatric eligibility condition.',
    synonyms: [
      'compensated liver disease',
      'compensated cirrhosis',
      '代偿期肝病',
      '代偿期肝硬化',
    ],
    sections: [
      {
        label: 'Supporting evidence',
        tone: 'positive',
        values: [
          'Explicit documentation of “compensated” or “compensated liver disease”',
          'Child-Pugh A (supporting evidence; interpret with clinical findings)',
          'Explicit documentation of compensated cirrhosis',
        ],
      },
      {
        label: 'Contrary evidence',
        tone: 'negative',
        values: [
          'Clinically confirmed cirrhosis-related ascites',
          'Variceal bleeding',
          'Overt hepatic encephalopathy',
          'Clinically confirmed manifestations of decompensated cirrhosis',
        ],
      },
    ],
    note: 'Child-Pugh A alone does not establish compensated status. K74.6 indicates cirrhosis but does not independently establish that it is compensated. Manifestations of decompensation require clinical assessment.',
  },
  nucleosideNaive: {
    id: 'nucleoside-naive',
    shortLabel: 'Nucleos(t)ide-naive',
    title: 'Nucleos(t)ide analogue set',
    subtitle: '核苷（酸）类似物集合',
    description:
      'Nucleos(t)ide analogues associated with treatment-naive status.',
    sections: [
      {
        label: 'Nucleos(t)ide analogues',
        values: [
          'Entecavir (恩替卡韦)',
          'Lamivudine (拉米夫定)',
          'Adefovir dipivoxil (阿德福韦酯)',
          'Telbivudine (替比夫定)',
          'Tenofovir disoproxil fumarate — TDF (富马酸替诺福韦二吡呋酯)',
          'Tenofovir alafenamide fumarate — TAF (富马酸丙酚替诺福韦)',
        ],
      },
    ],
  },
};

const includesAny = (text: string, values: string[]) =>
  values.some((value) => text.includes(value));

export function resolveMedicalKnowledge(
  row: Record<string, any>,
  drugName = '',
  drugNameEnglish = '',
): MedicalKnowledgeEntry[] {
  const rule = `${drugName} ${drugNameEnglish}`.toLowerCase();
  const text =
    `${row.normalized_constraint || ''} ${row.logical_label || ''}`.toLowerCase();
  const result: MedicalKnowledgeEntry[] = [];

  if (includesAny(rule, ['艾普拉唑', 'ilaprazole'])) {
    if (includesAny(text, ['十二指肠溃疡', 'duodenal ulcer'])) {
      result.push(KNOWLEDGE.duodenalUlcer!);
    }
    if (
      includesAny(text, [
        '反流性食管炎',
        'reflux esophagitis',
        'reflux oesophagitis',
      ])
    ) {
      result.push(KNOWLEDGE.refluxEsophagitis!);
    }
    if (
      includesAny(text, [
        '二线',
        'second-line',
        'second line',
        'first-line ppi',
        'prior ppi',
        'previous ppi',
        'proton pump inhibitor',
      ])
    ) {
      result.push(KNOWLEDGE.ppiFirstLine!);
    }
  }

  if (
    includesAny(rule, ['醋酸钙', 'calcium acetate']) &&
    includesAny(text, ['高磷血症', 'hyperphosphatemia', 'hyperphosphataemia'])
  ) {
    result.push(KNOWLEDGE.hyperphosphatemia!);
  }

  if (includesAny(rule, ['恩替卡韦', 'entecavir'])) {
    if (
      includesAny(text, [
        '慢性乙型肝炎',
        '慢性hbv',
        'chronic hepatitis b',
        'chronic hbv',
      ])
    ) {
      result.push(KNOWLEDGE.chronicHbv!);
    }
    if (
      includesAny(text, [
        '代偿性肝病',
        '代偿期肝病',
        'compensated liver',
        'compensated cirrhosis',
      ])
    ) {
      result.push(KNOWLEDGE.compensatedLiverDisease!);
    }
    if (
      includesAny(text, [
        '核苷初治',
        'nucleoside naive',
        'nucleoside-naive',
        'nucleoside-treatment-naive',
        'nucleos(t)ide naive',
        'nucleos(t)ide-naive',
      ])
    ) {
      result.push(KNOWLEDGE.nucleosideNaive!);
    }
  }

  return result;
}
