# The frozen checker on KramaBench, offline

No agent and no API: trap exposure from the data profile, and warnings on the reference solutions (all false alarms,
since the references are right). DAB krama reused the data of every domain but archeology.

| Domain | tasks | seen in DAB | exposed tasks (a table with a notable fact) | solutions replayed | false alarms (tasks) | warning kinds |
|---|---|---|---|---|---|---|
| archeology | 12 | no | 12 | 12 | 0 | - |
| astronomy | 12 | yes | 2 | 12 | 0 | - |
| biomedical | 9 | yes | 7 | 9 | 0 | - |
| environment | 20 | yes | 10 | 20 | 0 | - |
| legal | 30 | yes | 1 | 30 | 0 | - |
| wildfire | 21 | yes | 11 | 21 | 0 | - |

## Facts that expose tasks (one example table per kind)

- archeology worldcities: country: only 0% of values are numbers; the rest are text like 'Egypt'
- archeology worldcities: iso2: placeholders 'NA'
- archeology worldcities: admin_name: placeholders 'Nan'
- archeology roman_cities: Modern Toponym: placeholders 'Unknown' (3%)
- archeology roman_cities: Barrington Atlas Rank: placeholders '-' (1%); values '3', '4 or 5', '2', '-', '1'
- archeology roman_cities: Barrington Atlas Reference: placeholders '-' (1%)
- archeology roman_cities: End Date: placeholders 'NULL' (97%)
- archeology climateMeasurements_Sheet1: Unnamed: 29: 25% empty or null; written several ways: '-1.386215348701488' (41%), '0.703017587102776' (34%)
- archeology radiocarbon_database_regional_Sheet1: Lab code: placeholders '?' (1%); written several ways: 'MAMS-40726' (74%), 'LTL-16680A' (14%), 'LTL1154A' (6%)
- archeology radiocarbon_database_regional_Sheet1: Material: placeholders 'Unknown' (16%)
- archeology conflict_brecke: Conflict: values that may name one thing: 8 with a qualifier or a leading year added ('Byzantium (Bulgaria)' / 'Byzantium-Bulgaria', 'Netherlands (Civil war at Liege' / 'Netherlands (Civil war at Liege)', 'Russia (Deposition of Prince at Tmutarak' / 'Russia (D
- astronomy 58214_quiet: RCS_SIZE: only 0% of values are numbers; the rest are text like 'LARGE'
- astronomy goes_wu334_20160824_to_20161023: xrsa_flux: written several ways: '1e-09' (51%), '2.0513375e-09' (49%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Proteomics_Participant_ID: written several ways: 'C3L-00006' (88%), 'NX1' (12%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Country: placeholders 'NA' (33%); values 'NA', 'United States', 'Ukraine', 'Other_specify', 'Poland'; only 0% of values are numbers; the rest are text like 'United States'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Histologic_Grade_FIGO: placeholders 'NA' (44%); values 'NA', 'FIGO grade 2', 'FIGO grade 1', 'FIGO grade 3'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Myometrial_invasion_Specify: placeholders 'NA' (33%); values 'under 50 %', 'NA', '50 % or more', 'Not identified'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Histologic_type: placeholders 'NA' (32%); values 'Endometrioid', 'NA', 'Serous', 'Carcinosarcoma', 'Clear cell'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Treatment_naive: placeholders 'NA' (32%); values 'YES', 'NA', 'NO'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Tumor_purity: placeholders 'NA' (32%); values 'Normal', 'NA', 'Low'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Path_Stage_Primary_Tumor-pT: placeholders 'NA' (34%); values 'pT1a (FIGO IA)', 'NA', 'pT1b (FIGO IB)', 'pT2 (FIGO II)', 'pT3a (FIGO IIIA)', 'pT3b (FIGO IIIB)', 'pT1 (FIGO I)'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Path_Stage_Reg_Lymph_Nodes-pN: placeholders 'NA' (34%); values 'NA', 'pN0', 'pNX', 'pN1 (FIGO IIIC1)', 'pN2 (FIGO IIIC2)'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Clin_Stage_Dist_Mets-cM: placeholders 'NA' (34%); values 'cM0', 'NA', 'Staging Incomplete', 'cM1'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Path_Stage_Dist_Mets-pM: placeholders 'NA' (34%); values 'Staging Incomplete', 'NA', 'No pathologic evidence of distant metast', 'pM1'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: tumor_Stage-Pathological: placeholders 'NA' (34%); values 'Stage I', 'NA', 'Stage III', 'Stage II', 'Stage IV'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: FIGO_stage: placeholders 'NA' (34%); written several ways: 'IA' (61%), 'IIIC2' (5%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: LVSI: placeholders 'NA' (34%); values '0', 'NA', '1'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Age: placeholders 'NA' (34%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Diabetes: placeholders 'NA' (35%), 'Unknown'; values 'No', 'NA', 'Yes', 'Unknown'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Race: placeholders 'NA' (59%); values 'NA', 'White', 'Black or African American', ' White', 'Asian', 'Not Reported'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Gender: placeholders 'NA' (34%); values 'Female', 'NA'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Tumor_Site: placeholders 'NA' (34%); values 'Other, specify', 'NA', 'Anterior endometrium', 'Posterior endometrium'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Tumor_Site_Other: placeholders 'NA' (52%); values that may name one thing: 10 with a qualifier or a leading year added ('Entire Uterine Cavity' / 'Entire uterine cavity', 'Entire Uterine Cavity' / 'Entire uterine cavity.', 'Anterior and Posterior' / 'anterior 
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Tumor_Focality: placeholders 'NA' (34%); values 'Unifocal', 'NA', 'Multifocal'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Tumor_Size_cm: placeholders 'NA' (35%); written several ways: '2.9' (41%), '6' (24%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Estrogen_Receptor: placeholders 'NA' (34%), 'Unknown' (1%); values 'Cannot be determined', 'NA', 'Positive', 'Negative', 'Unknown'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Estrogen_Receptor_%: placeholders 'NA' (75%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Progesterone_Receptor_%: placeholders 'NA' (76%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: MLH1_Promoter_Hypermethylation: placeholders 'NA' (34%); values 'Cannot be determined', 'NA', 'Absent', 'Present'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Num_full_term_pregnancies: placeholders 'NA' (34%), 'Unknown' (8%), 'None' (7%); values 'NA', '2', '1', '4 or more', 'Unknown', 'None', '3'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: Stemness_score: placeholders 'NA' (26%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: TP53_ATM: placeholders 'NA' (33%); values '0', 'NA', '1'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: PI3K_PTEN: placeholders 'NA' (33%); values '1', 'NA', '0'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: CNV_AMP: placeholders 'NA' (35%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: CNV_class: placeholders 'NA' (35%); values 'CNV_LOW', 'NA', 'CNV_HIGH'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: CNV_idx: placeholders 'NA' (37%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: CNV_1q_DEL: placeholders 'NA' (33%); written several ways: '-0.016886191' (52%), '0' (13%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: CNV_4q_DEL: placeholders 'NA' (33%)
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: MSI_status: placeholders 'NA' (33%); values 'MSS', 'NA', 'MSI-H'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: POLE_subtype: placeholders 'NA' (33%); values 'No', 'NA', 'Yes'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: JAK1_MS_INDEL: placeholders 'NA' (33%); values 'WT', 'NA', 'MS_indel'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: WXS_normal_sample_type: placeholders 'NA' (33%); values 'Blood_normal', 'NA'
- biomedical 1_s2_0_S0092867420301070_mmc1_UCEC_CPTAC3_meta_table_V2_1: WXS_tumor_sample_type: placeholders 'NA' (33%); values 'Tumor', 'NA'
- environment water_body_testing_2002: County Description: values 'Barnstable', 'Middlesex', 'Worcester', 'Norfolk', 'Dukes', 'Essex', 'Berkshire', 'Franklin'; only 0% of values are numbers; the rest are text like 'Barnstable'
- environment monthly_precipitations_amherst: Year: written several ways: '2000' (90%), 'Mean' (10%)
- legal 2024_CSN_Fraud_Reports_by_Amount_Lost: Fraud Reports by Amount Lost: 14% empty or null; only 0% of values are numbers; the rest are text like ''
- wildfire noaa_wildfires_variabledescrip: Variable Name: written several ways: 'start_year' (38%), 'region' (19%), 'prim_threatened_aggregate' (14%), 'injuries_to_date_last' (11%)
- wildfire Fire_Weather_Data_2002_2014_2016: incident_number: only 0% of values are numbers; the rest are text like 'CA-ANF-3518'; written several ways: 'CA-ANF-3518' (86%), '06_981303' (9%)
- wildfire PublicView_RAWS_3515561676727363726: Region: placeholders 'NOT APPLICABLE'
- wildfire PublicView_RAWS_3515561676727363726: Unit: placeholders 'NOT APPLICABLE' (1%)

## Warnings on reference solutions

