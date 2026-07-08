from __future__ import annotations

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
CATEGORY_DIR = ROOT / "data" / "categories"


CATEGORY_SEEDS = [
    {
        "category_id": "performance_advance_payment_guarantee",
        "category_name": "履约保函、预付款保函",
        "aliases": ["履约保函", "预付款保函", "独立保函", "银行保函", "预付款保证函"],
        "classification_description": "本保函为独立保函，独立于基础合同及其他任何协议，开立人仅依据保函载明条款处理索赔，不受基础合同争议影响。",
        "major_terms": "保函类型、保函主体、保函金额与币种、支付条款、保函有效期或保证期间、转让条款、争议解决、生效条款、其他约定。",
        "classification_keywords": ["独立保函", "保函金额", "受益人", "申请人", "开立人", "索赔", "见索即付", "有效期", "保证期间"],
    },
    {
        "category_id": "bid_bond",
        "category_name": "投标保函",
        "aliases": ["投标保函", "投标保证函", "投标担保函"],
        "classification_description": "投标保函是不可撤销的独立保函，独立于招标文件、投标文件及其他协议，开立人仅依据保函载明条件处理索赔请求。",
        "major_terms": "保函基本信息、赔付条件、转让限制、有效期、担保责任解除、争议管辖、生效条款、其他约定。",
        "classification_keywords": ["投标人", "招标人", "投标保函", "不可撤销", "赔付条件", "担保责任解除", "有效期", "投标文件"],
    },
    {
        "category_id": "quality_guarantee",
        "category_name": "质量保函",
        "aliases": ["质量保函", "履约质量保证函", "质量保证函"],
        "classification_description": "质量保函是银行应申请人请求向受益人出具的担保文件，承诺在货物或服务质量不符合主合同约定时，于保函金额范围内承担赔付责任。",
        "major_terms": "保函基本信息、赔付条件、转让限制、有效期、担保责任解除、争议管辖。",
        "classification_keywords": ["质量保函", "受益人", "申请人", "货物质量", "维修", "更换", "赔付责任", "保函金额"],
    },
    {
        "category_id": "forfaiting_master_agreement",
        "category_name": "福费廷总协议",
        "aliases": ["福费廷总协议", "同业福费廷协议", "福费廷协议"],
        "classification_description": "同业福费廷业务协议是双方以约定价格买卖未到期债权的协议，债权通常由金融机构承付或保付确认付款担保。",
        "major_terms": "业务范围及币种、业务办理条件、业务办理流程、付款、声明与保证、通知与送达、法律适用与争议解决、协议生效、补充与终止。",
        "classification_keywords": ["福费廷", "未到期债权", "承付", "保付", "债权转让", "交易价格", "通知与送达", "业务办理流程"],
    },
    {
        "category_id": "factoring_contract",
        "category_name": "保理合同",
        "aliases": ["保理合同", "应收账款保理合同", "保理业务合同"],
        "classification_description": "保理合同是债权人与保理人之间签订的综合金融服务合同，围绕应收账款转让、融资、管理、催收及付款担保展开。",
        "major_terms": "合同一般条款、业务类型、服务范围、基础交易合同情况、应收账款信息、保理融资款或服务报酬及支付方式、应收账款登记、应收账款转让通知、保理专户。",
        "classification_keywords": ["保理人", "应收账款", "基础交易", "保理融资", "回款路径", "保理专户", "转让通知", "付款担保"],
    },
    {
        "category_id": "supply_chain_finance_contract",
        "category_name": "供应链金融合同",
        "aliases": ["供应链金融合同", "供应链融资合同", "供应链合作协议"],
        "classification_description": "供应链金融合同是围绕核心企业、上游供应商、下游经销商及金融机构之间的融资、结算、回款控制和风险缓释安排所签订的协议。",
        "major_terms": "参与主体、基础交易关系、融资安排、付款与回款路径、应收账款或存货控制、担保增信、违约责任、信息披露、争议解决。",
        "classification_keywords": ["供应链金融", "核心企业", "上游供应商", "下游经销商", "回款路径", "增信", "仓单", "应收账款"],
    },
    {
        "category_id": "syndicated_loan_front_docs",
        "category_name": "银团贷款前端文件",
        "aliases": ["银团贷款前端文件", "银团贷款委托书", "银团贷款邀请函", "信息备忘录"],
        "classification_description": "银团贷款前端文件是银团贷款项目启动阶段的法律与商业文件集合，用于确立贷款安排框架、推动银团组建并保障信息真实性。",
        "major_terms": "合同主体适格性、银团背景与利益冲突、银团贷款委托书、银团贷款邀请函、信息备忘录真实性确认。",
        "classification_keywords": ["银团贷款", "委托书", "邀请函", "信息备忘录", "牵头行", "代理行", "银团组建", "利益冲突"],
    },
    {
        "category_id": "syndicated_loan_master_contract",
        "category_name": "银团贷款主合同",
        "aliases": ["银团贷款主合同", "银团贷款协议", "银团授信协议"],
        "classification_description": "银团贷款主合同是银团成员与借款人、担保人约定贷款要素、提款条款、费用条款和限制事项的核心融资合同。",
        "major_terms": "合同基本信息、贷款要素、提款条款、费用条款、担保条款、借款人限制事项、诉讼主体、程序性条款。",
        "classification_keywords": ["银团贷款", "代理行", "牵头行", "提款", "参与行", "费用条款", "限制事项", "借款人"],
    },
    {
        "category_id": "syndicated_loan_guarantee_contract",
        "category_name": "银团贷款担保合同",
        "aliases": ["银团贷款担保合同", "银团保证合同", "银团贷款担保协议"],
        "classification_description": "银团贷款担保合同是担保人为银团贷款主合同项下全部债务提供连带责任担保的法律文书。",
        "major_terms": "担保范围、担保期间、保证责任、追偿权限制、与主合同一致的管辖条款。",
        "classification_keywords": ["银团贷款担保", "担保范围", "担保期间", "保证责任", "连带责任", "追偿权", "主合同一致"],
    },
    {
        "category_id": "procurement_contract",
        "category_name": "采购类合同",
        "aliases": ["采购类合同", "采购合同", "货物采购合同"],
        "classification_description": "采购类合同是约定一方支付价款获取货物所有权的协议。",
        "major_terms": "合同当事人、标的物名称规格数量质量、价款及支付方式、交货验收保修、违约责任、争议管辖。",
        "classification_keywords": ["采购合同", "标的物", "交货", "验收", "保修", "价款", "数量", "规格型号"],
    },
    {
        "category_id": "training_contract",
        "category_name": "培训类合同",
        "aliases": ["培训类合同", "培训合同", "培训服务协议"],
        "classification_description": "培训类合同是委托方委托培训方提供专业培训服务的协议。",
        "major_terms": "培训机构资质、培训内容课程讲师、费用支付方式、双方权利义务、知识产权归属、违约责任、争议管辖。",
        "classification_keywords": ["培训课程", "讲师", "培训机构", "课时", "培训服务", "课程安排", "培训费用", "知识产权归属"],
    },
    {
        "category_id": "maintenance_contract",
        "category_name": "维保类合同",
        "aliases": ["维保类合同", "维保合同", "维护保养合同", "维修保养合同"],
        "classification_description": "维保类合同是委托方委托专业机构对设备设施提供日常维护保养和维修服务的协议。",
        "major_terms": "维保物概况及地址、维保内容范围频率标准、维保期限、费用范围及支付方式、双方权利义务、配件更换规定、违约责任、争议管辖。",
        "classification_keywords": ["维保", "维护保养", "配件更换", "维保期限", "故障维修", "巡检", "维修服务", "设备设施"],
    },
    {
        "category_id": "technology_contract",
        "category_name": "技术类合同",
        "aliases": ["技术类合同", "技术合同"],
        "classification_description": "技术类合同是以技术开发、转让、许可、咨询、服务等为标的的协议。",
        "major_terms": "项目名称、合同标的、履行计划、进度期限地点、保密义务、技术成果归属和收益分配、验收标准方式、价款报酬及支付、违约责任、争议管辖。",
        "classification_keywords": ["技术成果", "技术转让", "技术许可", "验收标准", "成果归属", "收益分配", "保密义务", "技术服务"],
    },
    {
        "category_id": "technology_consulting_contract",
        "category_name": "技术咨询类合同",
        "aliases": ["技术咨询类合同", "技术咨询合同"],
        "classification_description": "技术咨询类合同是委托方委托受托方提供特定技术领域专业咨询服务的协议。",
        "major_terms": "咨询事项及成果要求、评价标准和验收方式、知识产权归属、费用标准及支付、违约责任、风险承担、争议管辖。",
        "classification_keywords": ["技术咨询", "咨询事项", "咨询报告", "评价标准", "风险承担", "验收方式", "咨询费用", "专业咨询服务"],
    },
    {
        "category_id": "technology_development_contract",
        "category_name": "技术开发类合同",
        "aliases": ["技术开发类合同", "技术开发合同"],
        "classification_description": "技术开发类合同是委托方委托受托方进行新技术、新产品、新材料等研究开发活动的协议。",
        "major_terms": "开发内容指标、费用支付方式、开发期限、知识产权归属、相互配合义务、成果交付验收、培训运维、违约责任、争议管辖。",
        "classification_keywords": ["技术开发", "开发内容", "研发", "成果交付", "知识产权归属", "开发期限", "新产品", "新材料"],
    },
    {
        "category_id": "technology_service_outsourcing_contract",
        "category_name": "技术服务外包合同",
        "aliases": ["技术服务外包合同", "技术外包合同", "IT服务外包合同"],
        "classification_description": "技术服务外包合同是委托方将信息技术服务等专业工作外包给服务公司的协议。",
        "major_terms": "服务资质范围、质量评判标准、结算方式、费用支付、禁止分包转包、知识产权归属、人员管理责任、违约责任、争议管辖。",
        "classification_keywords": ["技术服务外包", "信息技术服务", "分包转包", "服务资质", "结算方式", "驻场人员", "人员管理", "外包服务"],
    },
    {
        "category_id": "advertising_publication_contract",
        "category_name": "广告发布类合同",
        "aliases": ["广告发布类合同", "广告发布合同", "媒体投放合同"],
        "classification_description": "广告发布类合同是委托方委托广告发布者在特定媒体渠道发布广告内容的协议。",
        "major_terms": "发布事项、样稿件带、编排发布时间、费用及支付方式、发布监督、违约责任、知识产权归属、安全条款、争议管辖。",
        "classification_keywords": ["广告发布", "媒体渠道", "投放位置", "发布时间", "样稿", "漏发错发", "发布监督", "投放费用"],
    },
    {
        "category_id": "advertising_design_production_contract",
        "category_name": "广告设计制作类合同",
        "aliases": ["广告设计制作类合同", "广告设计制作合同", "广告制作合同"],
        "classification_description": "广告设计制作类合同是委托方委托受托方进行广告创意设计和平面视频制作等工作的协议。",
        "major_terms": "设计制作内容及要求、制作进程、验收标准及修改程序、工作成果移交、费用范围支付、知识产权归属、保密条款、违约责任、争议管辖。",
        "classification_keywords": ["广告设计", "广告制作", "创意设计", "样稿确认", "制作进程", "成果移交", "视频制作", "修改程序"],
    },
    {
        "category_id": "graphic_design_contract",
        "category_name": "平面设计类合同",
        "aliases": ["平面设计类合同", "平面设计合同", "视觉设计合同"],
        "classification_description": "平面设计类合同是委托方委托受托方进行视觉设计、图形创作等平面设计工作的协议。",
        "major_terms": "需求说明及风格要求、工作计划及交付成果、验收修改程序、分阶段价款支付、素材侵权责任、知识产权归属、保密约定、争议管辖。",
        "classification_keywords": ["平面设计", "视觉设计", "设计风格", "交付成果", "修改程序", "素材侵权", "著作权归属", "版式设计"],
    },
    {
        "category_id": "digital_marketing_promotion_agreement",
        "category_name": "网络营销推广类合作协议",
        "aliases": ["网络营销推广类合作协议", "网络营销推广协议", "营销推广合作协议", "自媒体推广协议"],
        "classification_description": "网络营销推广类合作协议是委托方委托合作方通过自媒体和网络渠道进行营销推广宣传的协议。",
        "major_terms": "推广方资质备案、内容发布安排、费用支付、发布效果审核、调研报告、变更中止条款、违约责任、争议管辖。",
        "classification_keywords": ["网络营销", "推广合作", "自媒体", "内容发布", "投放效果", "推广费用", "调研报告", "传播渠道"],
    },
    {
        "category_id": "copyright_portrait_contract",
        "category_name": "涉及著作权、肖像权类合同",
        "aliases": ["涉及著作权、肖像权类合同", "著作权许可合同", "肖像权授权合同", "肖像使用协议"],
        "classification_description": "涉及著作权、肖像权类合同是约定使用他人作品著作权或肖像权等无形资产的协议。",
        "major_terms": "主体适格、权利归属、使用许可范围期限、侵权责任、肖像授权许可、合同解除、违约责任、争议管辖。",
        "classification_keywords": ["著作权", "肖像权", "授权许可", "许可范围", "使用期限", "作品", "侵权责任", "无形资产"],
    },
    {
        "category_id": "confidentiality_contract",
        "category_name": "保密类合同",
        "aliases": ["保密类合同", "保密协议", "保密合同", "NDA"],
        "classification_description": "保密类合同是约定一方或双方对特定保密信息承担保密义务的协议。",
        "major_terms": "保密信息内涵外延、排除情形、披露范围约束、保密期限、资料返还销毁、可披露情形、违反救济方式、争议管辖。",
        "classification_keywords": ["保密信息", "保密义务", "NDA", "资料返还", "销毁", "排除情形", "披露范围", "保密期限"],
    },
    {
        "category_id": "agency_contract",
        "category_name": "代理类合同",
        "aliases": ["代理类合同", "代理合同", "委托代理协议"],
        "classification_description": "代理类合同是委托方委托代理人代为处理特定商务事务的协议。",
        "major_terms": "代理事项和权限范围、代理期限、代理费用计算方式、双方权利义务、知识产权保护、保密条款、违约责任、争议管辖。",
        "classification_keywords": ["代理人", "委托方", "代理权限", "代理事项", "代理期限", "代理费用", "商务事务", "授权范围"],
    },
    {
        "category_id": "general_service_contract",
        "category_name": "服务类合同",
        "aliases": ["服务类合同", "服务合同", "物业服务合同", "保洁服务合同"],
        "classification_description": "服务类合同是委托方委托服务方提供保管、物业、保洁等日常服务的协议。",
        "major_terms": "服务范围、内容、期限、质量评判标准、费用范围支付、禁止分包转包、人员管理责任、违约责任、争议管辖。",
        "classification_keywords": ["服务范围", "服务内容", "物业服务", "保洁服务", "服务期限", "服务标准", "人员管理", "分包转包"],
    },
    {
        "category_id": "canteen_operation_contract",
        "category_name": "食堂承包类合同",
        "aliases": ["食堂承包类合同", "食堂承包合同", "餐饮承包合同"],
        "classification_description": "食堂承包类合同是委托方将单位食堂运营管理整体承包给承包商的协议。",
        "major_terms": "承包商资质、餐费标准、用餐时间、食材选取监督、食品安全、消防安全、评价考核机制、承包期限、费用结算、风险责任划分。",
        "classification_keywords": ["食堂承包", "餐费标准", "食品安全", "消防安全", "食材", "用餐时间", "承包期限", "考核机制"],
    },
    {
        "category_id": "security_service_contract",
        "category_name": "安保服务类合同",
        "aliases": ["安保服务类合同", "安保服务合同", "保安服务合同"],
        "classification_description": "安保服务类合同是委托方委托专业保安机构提供安全保卫服务的协议。",
        "major_terms": "安保服务内容和标准、费用支付、双方权利义务、违约责任、合同变更解除、争议管辖。",
        "classification_keywords": ["安保服务", "保安服务", "安全保卫", "巡逻", "值守", "安保人员", "服务标准", "应急处置"],
    },
    {
        "category_id": "labor_outsourcing_contract",
        "category_name": "劳务外包合同",
        "aliases": ["劳务外包合同", "劳务外包协议", "劳务承包合同"],
        "classification_description": "劳务外包合同是委托方将某项目或服务整体外包给外包公司的协议。",
        "major_terms": "外包资质、标的质量标准、结算方式、外包公司对劳动者管理责任、验收标准、违约责任、争议管辖。",
        "classification_keywords": ["劳务外包", "外包公司", "劳动者管理", "结算方式", "验收标准", "项目外包", "用工管理", "外包资质"],
    },
]


def build_payload(seed: dict) -> dict:
    return {
        "category_id": seed["category_id"],
        "version": "v1",
        "skill_version": "v0",
        "category_name": seed["category_name"],
        "aliases": seed["aliases"],
        "classification_description": seed["classification_description"],
        "contract_description": seed["classification_description"],
        "major_terms": seed["major_terms"],
        "classification_keywords": seed["classification_keywords"],
        "review_enabled": False,
        "risk_groups": [],
    }


def main() -> None:
    CATEGORY_DIR.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    skipped: list[str] = []

    for seed in CATEGORY_SEEDS:
        output_path = CATEGORY_DIR / f"{seed['category_id']}_v1.yaml"
        if output_path.exists():
            skipped.append(output_path.name)
            continue

        payload = build_payload(seed)
        yaml_text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, width=120)
        output_path.write_text(yaml_text, encoding="utf-8")
        created.append(output_path.name)

    print(f"created={len(created)}")
    for name in created:
        print(f"+ {name}")
    print(f"skipped={len(skipped)}")
    for name in skipped:
        print(f"= {name}")


if __name__ == "__main__":
    main()
