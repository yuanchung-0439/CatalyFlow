"""產生「文件分類 40 份」示範測試集：公文、合約、報告、其他各 10 份 Word 文件。

內容由固定的模板與固定亂數種子組合而成，人名、機關與公司都是虛構的，不含任何真實資料。
用法：uv run python scripts/make_demo_documents.py（在 backend 資料夾執行）
"""

import json
import random
from datetime import datetime
from pathlib import Path

from docx import Document

OUTPUT = Path(__file__).resolve().parents[2] / "templates" / "testsets" / "document-classification"
FIXED_TIME = datetime(2026, 1, 1)

AGENCIES = ["青嵐市政府環境局", "澄湖縣教育處", "北岬市交通局", "雲杉縣文化局", "白沙市社會局"]
COMPANIES = [
    "晨光資訊股份有限公司",
    "藍鯨物流有限公司",
    "松果設計工作室",
    "遠帆製造股份有限公司",
    "綠野餐飲有限公司",
    "星砂科技股份有限公司",
]
PEOPLE = ["林小晴", "陳柏安", "王雨薇", "張子豪", "李若彤", "黃書恆", "吳品妍", "周承翰"]
TOPICS = ["資源回收站設置", "校園午餐供應", "公車路線調整", "藝文場館開放時間", "長者共餐據點"]
GOODS = ["網站維護服務", "倉儲搬運服務", "品牌識別設計", "零件代工", "員工午餐團膳", "雲端主機租用"]
SUBJECTS = ["第三季營運", "年度客戶滿意度", "新產品試賣", "門市人流", "能源使用"]


def official(rng: random.Random, n: int) -> list[str]:
    agency, topic = rng.choice(AGENCIES), rng.choice(TOPICS)
    return [
        f"{agency} 函",
        f"受文者：{rng.choice(AGENCIES)}",
        f"發文日期：中華民國 115 年 {rng.randint(1, 12)} 月 {rng.randint(1, 28)} 日",
        f"發文字號：{agency[:2]}字第 1150{n:04d} 號",
        "速別：普通件",
        f"主旨：檢送本局「{topic}」執行計畫一份，請查照。",
        "說明：",
        "一、依據本府 115 年度施政計畫辦理。",
        f"二、本案預計於 {rng.randint(2, 6)} 個月內完成，請貴單位協助轉知所屬。",
        "三、如有疑義，請洽本局承辦人。",
        "正本：如受文者",
        f"副本：本局{rng.choice(['秘書室', '綜合規劃科', '會計室'])}",
        f"局長 {rng.choice(PEOPLE)}",
    ]


def contract(rng: random.Random, n: int) -> list[str]:
    a, b = rng.sample(COMPANIES, 2)
    goods, amount = rng.choice(GOODS), rng.randint(5, 90) * 10000
    return [
        f"{goods}合約書",
        f"立合約書人：{a}（以下簡稱甲方）、{b}（以下簡稱乙方）",
        "雙方同意訂立本合約，條款如下：",
        f"第一條 標的：乙方提供甲方{goods}，範圍詳如附件。",
        f"第二條 期間：自 115 年 {rng.randint(1, 6)} 月 1 日起至 115 年 12 月 31 日止。",
        f"第三條 價金：總價新台幣 {amount:,} 元，"
        f"於驗收合格後 {rng.choice([15, 30, 45])} 日內付款。",
        "第四條 違約：任一方違反本合約，他方得以書面通知限期改善，逾期未改善得終止本合約。",
        "第五條 保密：雙方對因本合約知悉之對方營業資訊負保密義務。",
        "第六條 管轄：因本合約涉訟時，雙方同意以甲方所在地之地方法院為第一審管轄法院。",
        f"甲方代表人：{rng.choice(PEOPLE)}",
        f"乙方代表人：{rng.choice(PEOPLE)}",
        f"中華民國 115 年 {rng.randint(1, 6)} 月 {rng.randint(1, 28)} 日",
    ]


def report(rng: random.Random, n: int) -> list[str]:
    company, subject = rng.choice(COMPANIES), rng.choice(SUBJECTS)
    growth = rng.randint(-8, 15)
    return [
        f"{company} {subject}分析報告",
        f"撰寫：{rng.choice(PEOPLE)}　期間：115 年第 {rng.randint(1, 4)} 季",
        "一、摘要",
        f"本期{subject}較上期{'成長' if growth >= 0 else '下滑'} {abs(growth)}%，"
        "主要受季節因素與促銷活動影響。",
        "二、資料來源與方法",
        f"彙整內部系統紀錄 {rng.randint(800, 5000)} 筆，並與去年同期比較。",
        "三、主要發現",
        f"1. 北區表現最佳，占整體 {rng.randint(30, 50)}%。",
        f"2. 回訪比例為 {rng.randint(20, 60)}%，較上期 {rng.choice(['提高', '持平', '降低'])}。",
        "四、建議",
        "建議下季加強線上通路，並持續追蹤成本變化。",
    ]


def other(rng: random.Random, n: int) -> list[str]:
    kind = rng.choice(["menu", "notice", "recipe", "travel", "minutes"])
    if kind == "menu":
        return [
            "本週員工餐廳菜單",
            "週一：滷雞腿、炒青菜、味噌湯",
            "週二：咖哩飯、涼拌小黃瓜",
            "週三：清蒸魚、蒜炒高麗菜",
            "週四：牛肉麵",
            "週五：蔬菜炒飯、玉米濃湯",
        ]
    if kind == "notice":
        return [
            "社區公告",
            f"本大樓將於 {rng.randint(1, 28)} 日上午進行電梯保養，",
            "保養期間請改走樓梯，",
            "造成不便敬請見諒。",
            "管理委員會 敬啟",
        ]
    if kind == "recipe":
        return [
            "番茄炒蛋做法",
            "材料：番茄兩顆、雞蛋三顆、蔥一支、鹽少許。",
            "1. 番茄切塊，雞蛋打散。",
            "2. 先炒蛋至半熟盛起。",
            "3. 炒番茄出汁後放回蛋，加鹽調味。",
        ]
    if kind == "travel":
        return [
            f"{rng.choice(['花東', '澎湖', '阿里山'])}三日遊行程",
            "第一天：搭車出發，傍晚入住民宿。",
            "第二天：步道健行、品嚐在地小吃。",
            "第三天：參觀市集後返程。",
            "備註：請攜帶雨具與薄外套。",
        ]
    return [
        f"讀書會紀錄（第 {n} 次）",
        f"出席：{'、'.join(rng.sample(PEOPLE, 3))}",
        "本次共讀《時間的形狀》第三章，",
        "大家分享了各自的生活作息調整心得。",
        "下次聚會改到週四晚上。",
    ]


CATEGORIES = [
    ("公文", "official", official),
    ("合約", "contract", contract),
    ("報告", "report", report),
    ("其他", "other", other),
]


def write(lines: list[str], path: Path) -> None:
    document = Document()
    document.core_properties.author = "CatalyFlow 示範資料"
    document.core_properties.comments = ""
    document.core_properties.created = FIXED_TIME
    document.core_properties.modified = FIXED_TIME
    document.add_heading(lines[0], level=1)
    for line in lines[1:]:
        document.add_paragraph(line)
    document.save(str(path))


def main() -> None:
    rng = random.Random(20260101)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    cases = []
    for label, slug, build in CATEGORIES:
        for n in range(1, 11):
            name = f"{slug}-{n:02d}.docx"
            write(build(rng, n), OUTPUT / name)
            cases.append({"input": name, "expected": label})
    rng.shuffle(cases)  # 打散順序，避免同類文件連在一起
    (OUTPUT / "cases.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已產生 {len(cases)} 份文件：{OUTPUT}")


if __name__ == "__main__":
    main()
