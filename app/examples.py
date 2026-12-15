import json
from .config import ROOT
from .schemas import MailResult


def mail_examples():
    values = json.loads((ROOT / "fixtures/mail.json").read_text(encoding="utf-8"))
    for row in values:
        MailResult.model_validate(row["result"])
    return values


def mail_example(reason: str):
    row = mail_examples()[0]
    return {"is_example": True, "message": reason, "example_input": row["text"], "result": row["result"]}
