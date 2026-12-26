import logging, re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
LONGNUM = re.compile(r"(?<!\d)\d{6,}(?!\d)")
BEARER = re.compile(r"(Bearer\s+)\S+", re.I)


def mask(text, names=()):
    """Remove PII before text reaches a log line or an LLM prompt."""
    if not text:
        return text
    text = BEARER.sub(r"\1[KEY]", str(text))
    text = EMAIL.sub("[EMAIL]", text)
    text = PHONE.sub("[PHONE]", text)
    text = LONGNUM.sub("[NUMBER]", text)
    for name in names:
        for part in str(name or "").split():
            if len(part) > 2:
                text = re.sub(re.escape(part), "[NAME]", text, flags=re.I)
    return text


def mask_phone(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    return "******" + digits[-4:] if len(digits) >= 4 else ""


class MaskingFilter(logging.Filter):
    def filter(self, record):
        record.msg, record.args = mask(record.getMessage()), ()
        return True


def setup_logging():
    handler = logging.StreamHandler()
    handler.addFilter(MaskingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
