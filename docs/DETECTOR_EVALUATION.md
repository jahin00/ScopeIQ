# ScopeIQ brief-element detector evaluation

Corpus: 12 synthetic briefs (E-commerce / retail, Education, Finance / fintech, General / SaaS, Healthcare, Logistics / delivery) in `test_briefs/synthetic/`, 180 element labels (15 per brief).

> **Provisional:** ground-truth labels are draft (drafted by Muse from the rubric in `numbers_integrity.ELEMENT_RUBRIC`) and pending Jahin's spot-check. The detector was not tuned against this corpus; numbers below are as measured, misses included. Small corpus (n=12 briefs) — treat per-element figures as indicative, not statistically tight.

## Headline

- Exact 3-class (absent/vague/specified) accuracy: **137/180 = 0.761**
- Presence detection (non-absent vs absent): precision **0.989**, recall **0.729** (TP 94, FP 1, FN 35)
- Specified detection (specified vs not): precision **0.950**, recall **0.884** (TP 76, FP 4, FN 10)

## Per element

| Element | Exact acc. | Presence P | Presence R | Specified P | Specified R |
|---|---|---|---|---|---|
| goals | 0.667 | 1.000 | 0.600 | 1.000 | 0.833 |
| problem | 0.917 | 1.000 | 0.833 | 1.000 | 0.833 |
| users | 0.667 | 1.000 | 0.667 | 1.000 | 1.000 |
| features | 0.583 | 1.000 | 0.750 | 0.875 | 0.875 |
| platforms | 0.667 | 1.000 | 0.636 | 1.000 | 1.000 |
| budget | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| timeline | 0.667 | 1.000 | 0.667 | 1.000 | 1.000 |
| integrations | 0.667 | 1.000 | 0.727 | 1.000 | 0.857 |
| content | 0.500 | 1.000 | 0.250 | 1.000 | 0.333 |
| metrics | 0.917 | 1.000 | 0.833 | 1.000 | 0.833 |
| stakeholders | 0.750 | 0.875 | 0.875 | 1.000 | 0.833 |
| design | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| hosting | 0.917 | 1.000 | 1.000 | 0.833 | 1.000 |
| maintenance | 0.833 | 1.000 | 0.800 | 0.750 | 1.000 |
| competitors | 0.667 | 1.000 | 0.500 | 0.667 | 1.000 |

## Confusion matrix (rows = truth, columns = predicted)

| truth \ predicted | absent | vague | specified |
|---|---|---|---|
| absent | 50 | 1 | 0 |
| vague | 28 | 11 | 4 |
| specified | 7 | 3 | 76 |

## Misses (43)

| Brief | Element | Truth | Predicted |
|---|---|---|---|
| syn01_clinic_appointments | goals | specified | absent |
| syn01_clinic_appointments | content | specified | absent |
| syn01_clinic_appointments | metrics | specified | absent |
| syn01_clinic_appointments | stakeholders | specified | vague |
| syn01_clinic_appointments | maintenance | vague | absent |
| syn02_telehealth_vague | features | vague | absent |
| syn02_telehealth_vague | platforms | vague | absent |
| syn02_telehealth_vague | timeline | vague | absent |
| syn02_telehealth_vague | integrations | vague | absent |
| syn02_telehealth_vague | competitors | vague | absent |
| syn03_fashion_ecommerce | hosting | vague | specified |
| syn04_marketplace_thin | users | vague | absent |
| syn04_marketplace_thin | timeline | vague | absent |
| syn04_marketplace_thin | integrations | vague | absent |
| syn05_school_lms | content | specified | absent |
| syn05_school_lms | competitors | vague | absent |
| syn06_home_tutoring_vague | goals | vague | absent |
| syn06_home_tutoring_vague | features | vague | absent |
| syn06_home_tutoring_vague | platforms | vague | absent |
| syn06_home_tutoring_vague | timeline | vague | absent |
| syn06_home_tutoring_vague | integrations | vague | absent |
| syn07_courier_logistics | problem | specified | absent |
| syn07_courier_logistics | content | specified | absent |
| syn07_courier_logistics | competitors | vague | absent |
| syn08_warehouse_internal | goals | vague | absent |
| syn08_warehouse_internal | users | vague | absent |
| syn08_warehouse_internal | features | vague | specified |
| syn08_warehouse_internal | integrations | specified | vague |
| syn08_warehouse_internal | content | vague | absent |
| syn08_warehouse_internal | stakeholders | absent | vague |
| syn09_fintech_wallet | content | specified | absent |
| syn10_sme_lending | users | vague | absent |
| syn10_sme_lending | features | vague | absent |
| syn10_sme_lending | platforms | vague | absent |
| syn10_sme_lending | content | vague | absent |
| syn11_hr_attendance_saas | maintenance | vague | specified |
| syn12_shop_inventory_saas | goals | vague | absent |
| syn12_shop_inventory_saas | users | vague | absent |
| syn12_shop_inventory_saas | features | specified | vague |
| syn12_shop_inventory_saas | platforms | vague | absent |
| syn12_shop_inventory_saas | timeline | vague | absent |
| syn12_shop_inventory_saas | stakeholders | vague | absent |
| syn12_shop_inventory_saas | competitors | vague | specified |

## How to read this

- Presence precision/recall answers: does the detector notice the element is mentioned at all?
- Specified precision/recall answers the harder question: does it correctly judge whether the mention carries concrete detail? This drives the estimability verdict, so it is the number to watch.
- Known pattern limits visible in the misses: synonym wording the patterns do not cover (false absents) and keyword co-occurrence read as an itemised feature list (false specified). Fixing these by tuning to this corpus would inflate the figures; any pattern change needs fresh labelled briefs.

Reproduce: `python3 detector_evaluation.py` (rewrites this file).
