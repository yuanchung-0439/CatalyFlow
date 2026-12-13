"""掃描資料庫所有文字欄位，找出不該出現的原文（測試共用）。"""

from sqlalchemy import text

# 使用者自己提供的原始資料，不是 CatalyFlow 產生的執行紀錄：
# 知識庫的向量資料表存放上傳文件的段落
EXCLUDED_TABLES = {
    "alembic_version", "langchain_pg_embedding", "langchain_pg_collection",
    "test_cases",  # 測試案例保存使用者上傳的原始資料集，供兩個版本重複執行。
}


async def find_raw_pii(session, needles: list[str]) -> list[str]:
    columns = await session.execute(
        text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "AND data_type IN ('text', 'character varying', 'jsonb', 'json')"
        )
    )
    found = []
    for table, column in columns.all():
        if table in EXCLUDED_TABLES:
            continue
        for needle in needles:
            count = await session.scalar(
                text(f'SELECT count(*) FROM "{table}" WHERE "{column}"::text LIKE :needle'),
                {"needle": f"%{needle}%"},
            )
            if count:
                found.append(f"{table}.{column}")
    return sorted(set(found))
