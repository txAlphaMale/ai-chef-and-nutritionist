// The extra lab results the import preview can carry beyond the main table
// columns. Mirrors backend/app/services/health_metrics.py (key = the
// HealthMetricEntry field, unit fixed by the field name).
export const EXTRA_LAB_FIELDS = [
  { key: "non_hdl_mg_dl", label: "Non-HDL", unit: "mg/dL" },
  { key: "fasting_insulin_uiu_ml", label: "Fasting insulin", unit: "µIU/mL" },
  { key: "uric_acid_mg_dl", label: "Uric acid", unit: "mg/dL" },
  { key: "alt_u_l", label: "ALT", unit: "U/L" },
  { key: "ast_u_l", label: "AST", unit: "U/L" },
  { key: "hscrp_mg_l", label: "hs-CRP", unit: "mg/L" },
  { key: "creatinine_mg_dl", label: "Creatinine", unit: "mg/dL" },
  { key: "egfr_ml_min", label: "eGFR", unit: "mL/min" },
  { key: "ferritin_ng_ml", label: "Ferritin", unit: "ng/mL" },
  { key: "vitamin_d_ng_ml", label: "Vitamin D", unit: "ng/mL" },
  { key: "b12_pg_ml", label: "B12", unit: "pg/mL" },
  { key: "folate_ng_ml", label: "Folate", unit: "ng/mL" },
  { key: "tsh_miu_l", label: "TSH", unit: "mIU/L" },
  { key: "ttg_iga_u_ml", label: "tTG-IgA", unit: "U/mL" },
  { key: "sodium_mmol_l", label: "Sodium", unit: "mmol/L" },
  { key: "potassium_mmol_l", label: "Potassium", unit: "mmol/L" },
];
