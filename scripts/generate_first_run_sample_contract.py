from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


OUTPUT_PATH = Path("sample_contracts/首单联调-同业借款协议-测试样本.docx")


def set_default_font(document: Document) -> None:
    style = document.styles["Normal"]
    style.font.name = "SimSun"
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "SimSun")
    style.font.size = Pt(12)

    for style_name, size in [("Heading 1", 16), ("Heading 2", 14)]:
        style = document.styles[style_name]
        style.font.name = "SimHei"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "SimHei")
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(31, 77, 120)


def set_page(document: Document) -> None:
    section = document.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)


def add_center_title(document: Document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_after = Pt(12)
    run = paragraph.add_run(text)
    run.bold = True
    run.font.name = "SimHei"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "SimHei")
    run.font.size = Pt(18)


def add_party_block(document: Document) -> None:
    lines = [
        "甲方（出借方）：江苏苏州农村商业银行股份有限公司",
        "地址：苏州市吴中区东吴北路 68 号",
        "法定代表人：张某某",
        "联系人：公司金融部",
        "联系方式：0512-88886666",
        "",
        "乙方（借入方）：江苏某科技发展有限公司",
        "地址：江苏省南京市建邺区江东中路 188 号",
        "法定代表人：李某",
        "联系人：财务负责人",
        "联系方式：025-66668888",
    ]
    for line in lines:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(3)
        paragraph.add_run(line)


def add_section(document: Document, title: str, paragraphs: list[str]) -> None:
    document.add_heading(title, level=1)
    for text in paragraphs:
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.first_line_indent = Inches(0.28)
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.add_run(text)


def add_signature_block(document: Document) -> None:
    ending = document.add_paragraph("（以下无正文）")
    ending.paragraph_format.space_after = Pt(6)
    rows = [
        "甲方（公章）：________________________",
        "法定代表人或授权代表：________________",
        "签署日期：______年______月______日",
        "乙方（公章）：________________________",
        "法定代表人或授权代表：________________",
        "签署日期：______年______月______日",
    ]
    for row in rows:
        paragraph = document.add_paragraph(row)
        paragraph.paragraph_format.space_after = Pt(3)


def build_document() -> Document:
    document = Document()
    set_default_font(document)
    set_page(document)
    add_center_title(document, "同业借款协议（首单联调测试样本）")

    intro = (
        "甲乙双方基于平等、自愿和诚实信用原则，就乙方向甲方申请同业借款事宜进行协商，"
        "为明确双方权利义务，根据相关法律法规，订立本协议。"
    )
    document.add_paragraph(intro)
    add_party_block(document)

    add_section(
        document,
        "一、借款金额、币种、期限与划款",
        [
            "1.1 甲方向乙方提供人民币伍仟万元整（小写：50,000,000.00 元）的同业借款。",
            "1.2 借款期限为 6 个月，自 2026 年 7 月 15 日起至 2027 年 1 月 14 日止。甲方有权根据自身资金安排调整实际划款日期，起息日原则上以划款日为准。",
            "1.3 借款资金划入乙方指定账户。乙方账户信息由乙方另行通知甲方，甲方在收到通知后可办理划款。",
            "1.4 乙方提出借款申请后，甲方可根据内部审批、市场情况及双方后续沟通情况决定是否实际放款。",
        ],
    )

    add_section(
        document,
        "二、借款用途",
        [
            "2.1 本笔借款原则上用于补充乙方日常流动资金需求。",
            "2.2 在不影响乙方正常经营的前提下，乙方可根据经营需要对借款用途进行调整，并在事后通知甲方。",
        ],
    )

    add_section(
        document,
        "三、借款利率与计息方式",
        [
            "3.1 本协议项下借款执行固定年利率 2.80%。",
            "3.2 利息自甲方实际划款之日起按实际占用天数计算，按 360 天为一年。",
            "3.3 正常利息按季支付；如乙方未按期支付，双方可另行协商后续处理方式。",
        ],
    )

    add_section(
        document,
        "四、放款前提与用款条件",
        [
            "4.1 乙方应向甲方提供营业执照、法定代表人身份证明、董事会或有权机构决议等资料。",
            "4.2 甲方认为乙方提交的资料基本满足要求后，可安排放款。",
            "4.3 乙方承诺所提交资料真实、准确、完整，但若存在一般性瑕疵，不影响甲方已作出的放款决定。",
        ],
    )

    add_section(
        document,
        "五、还款安排",
        [
            "5.1 乙方应于借款到期日一次性归还全部本金，利息按季支付。",
            "5.2 甲方可提前 2 个工作日通知乙方相关还款安排，乙方应予以配合。",
            "5.3 乙方如需提前还款，应至少提前 1 个工作日通知甲方，经甲方同意后办理。",
        ],
    )

    add_section(
        document,
        "六、陈述、保证与承诺",
        [
            "6.1 乙方声明其系依法设立并有效存续的企业法人，具备签署和履行本协议的权利能力与行为能力。",
            "6.2 乙方承诺其签署本协议已取得必要授权，但乙方未能及时补充部分授权文件的，不影响本协议继续履行。",
            "6.3 乙方应在发生可能影响其履约能力的重大事项后及时通知甲方。",
        ],
    )

    add_section(
        document,
        "七、违约事件与违约责任",
        [
            "7.1 乙方未按约定支付利息或归还本金、擅自改变借款用途、提供虚假资料、未履行通知义务的，构成违约。",
            "7.2 乙方发生违约时，甲方有权宣布借款提前到期，并要求乙方限期整改。",
            "7.3 对于乙方违约造成的损失，双方应本着友好协商原则解决；协商不成的，乙方承担相应责任。",
        ],
    )

    add_section(
        document,
        "八、合同变更与解除",
        [
            "8.1 本协议变更应由双方协商一致并签署书面补充协议。",
            "8.2 因法律法规、监管政策、市场环境变化等原因需要调整本协议条款的，甲方可通过邮件或短信方式通知乙方；乙方在 3 个工作日内未提出书面异议的，视为同意相关调整。",
            "8.3 如乙方信用状况明显恶化或甲方认为存在影响资金安全的情形，甲方有权解除本协议。",
        ],
    )

    add_section(
        document,
        "九、争议解决与通知送达",
        [
            "9.1 因本协议引起的或与本协议有关的争议，由双方友好协商解决；协商不成的，提交乙方所在地有管辖权的人民法院诉讼解决。",
            "9.2 双方确认本协议首页载明的联系人、联系电话、电子邮箱、微信号均可作为有效送达方式。一方发送后即视为送达，对方联系方式变更未及时通知的，后果由其自行承担。",
        ],
    )

    add_section(
        document,
        "十、合同生效",
        [
            "10.1 本协议自双方法定代表人或授权代表签字之日起生效。",
            "10.2 本协议一式贰份，甲乙双方各执壹份，具有同等法律效力。",
        ],
    )

    add_signature_block(document)
    return document


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    document = build_document()
    document.save(OUTPUT_PATH)
    print(f"Generated: {OUTPUT_PATH.resolve()}")


if __name__ == "__main__":
    main()
