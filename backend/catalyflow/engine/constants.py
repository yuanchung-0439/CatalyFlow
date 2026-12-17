"""引擎共用的模型名稱、提示詞與上限。"""

JUDGE_MODEL = "qwen3:4b-instruct"
EMBEDDING_MODEL = "bge-m3"
KNOWLEDGE_TEMPLATE = "以下是知識庫中找到的參考資料：\n{context}\n\n問題：{question}"
JUDGE_TEMPLATE = (
    "請判斷以下內容是否符合條件，只回答「是」或「否」。\n條件：{condition}\n內容：{text}"
)
# 模型的回答要以「是」開頭才算符合；「否，這不是…」「不是」都不算
JUDGE_YES = r"\W*是"
TOOL_CALL_LIMIT = 8
DEFAULT_TEMPERATURE = 0.2
# 實測：breeze2:8b 3 次委派 0 次成功，qwen3:4b-instruct 3 次全成功
RESEARCH_SUPERVISOR_MODEL = "qwen3:4b-instruct"
