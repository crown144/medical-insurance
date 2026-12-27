READMISSION_RULE_NAME = '同院同诊断15日内再次入院'
UNMATCHED_DRUG_SALE_RULE_NAME = '医保结算药品缺少销售记录'

HAINAN_SQL_RULES = {
    READMISSION_RULE_NAME: {
        'rule_type': '住院审核',
        'description': '筛查同一患者在同一医疗机构因相同诊断再次入院，两次入院日期相差不足15天的记录。',
        'remark': '日期范围按第二次入院时间筛选，包含开始日期，不包含结束日期。',
        'sql_content': """
SELECT
    a.fixmedins_name,
    a.fixmedins_code,
    a.certno,
    a.ipt_otp_no AS FIRST_INHOS_NO,
    b.ipt_otp_no AS SECOND_INHOS_NO,
    a.adm_time AS FIRST_DATE,
    b.adm_time AS SECOND_DATE,
    a.otp_wm_diag,
    DATEDIFF(b.adm_time, a.adm_time) AS DAYS
FROM mdtrt_d a
JOIN mdtrt_d b
    ON a.certno = b.certno
    AND a.fixmedins_code = b.fixmedins_code
    AND a.otp_wm_diag = b.otp_wm_diag
    AND b.adm_time > a.dscg_time
    AND DATEDIFF(b.adm_time, a.adm_time) < 15
    AND SUBSTR(a.otp_wm_diag_dise_code, 1, 3) = SUBSTR(b.otp_wm_diag_dise_code, 1, 3)
WHERE a.vali_flag = '0'
    AND b.vali_flag = '0'
    AND a.adm_time IS NOT NULL
    AND a.dscg_time IS NOT NULL
    AND b.adm_time IS NOT NULL
    AND b.dscg_time IS NOT NULL
    AND b.adm_way_code <> '2'
    AND SUBSTR(a.otp_wm_diag_dise_code, 1, 1) <> 'C'
    AND SUBSTR(a.otp_wm_diag_dise_code, 1, 3) <> 'N18'
    AND a.otp_wm_diag NOT LIKE '%肿瘤%'
    AND a.otp_wm_diag NOT LIKE '%白血病%'
    AND a.otp_wm_diag NOT LIKE '%新生儿%'
    AND a.otp_wm_diag NOT LIKE '%高危儿%'
    AND a.certno IS NOT NULL
    AND a.certno NOT LIKE '%未办%'
    AND a.certno NOT LIKE '%-%'
    AND b.adm_time >= '{{START_DATE}}'
    AND b.adm_time < '{{END_DATE}}'
""".strip(),
    },
    UNMATCHED_DRUG_SALE_RULE_NAME: {
        'rule_type': '药品结算审核',
        'description': '按结算、人员、处方和药品编码查找没有正净销量销售记录的医保结算药品。',
        'remark': '按原规则查询源库全量记录，执行日期不参与筛选。缺失的销售字段返回空值。',
        'sql_content': """
SELECT
    f.setl_id,
    f.psn_no,
    f.rx_drord_no,
    f.hilist_code,
    f.hilist_name AS settle_drug_name,
    f.spec AS settle_spec,
    f.settle_cnt,
    f.settle_price,
    s.prod_code AS actual_prod_code,
    s.actual_cnt,
    s.actual_price,
    '医保结算药品未在销售记录中找到对应记录' AS abnormal_reason
FROM (
    SELECT
        setl_id,
        psn_no,
        rx_drord_no,
        med_list_codg,
        hilist_code,
        hilist_name,
        medins_list_name,
        spec,
        SUM(cnt) AS settle_cnt,
        AVG(pric) AS settle_price
    FROM fee_list_d
    WHERE vali_flag = '1' AND list_type = '1'
    GROUP BY setl_id, psn_no, rx_drord_no, med_list_codg, hilist_code, hilist_name, medins_list_name, spec
) f
LEFT JOIN (
    SELECT
        setl_id,
        psn_no,
        rxno,
        prod_code,
        SUM(CASE WHEN sell_type = '1' THEN sel_retn_cnt
                 WHEN sell_type = '2' THEN -sel_retn_cnt ELSE 0 END) AS actual_cnt,
        AVG(finl_trns_pric) AS actual_price
    FROM trns_sell
    WHERE invd_flag = '0' AND trns_data_souc = '1'
    GROUP BY setl_id, psn_no, rxno, prod_code
    HAVING SUM(CASE WHEN sell_type = '1' THEN sel_retn_cnt
                    WHEN sell_type = '2' THEN -sel_retn_cnt ELSE 0 END) > 0
) s
    ON s.setl_id = f.setl_id
    AND s.psn_no = f.psn_no
    AND s.rxno = f.rx_drord_no
    AND s.prod_code = f.med_list_codg
WHERE s.setl_id IS NULL
""".strip(),
    },
}
