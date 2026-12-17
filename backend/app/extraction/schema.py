"""The structured output contract for an invoice."""
from pydantic import BaseModel, Field

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]
REQUIRED_FIELDS = ["invoice_number", "invoice_date", "supplier_name", "total"]


class LineItem(BaseModel):
    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None


class InvoiceData(BaseModel):
    invoice_number: str | None = None
    invoice_date: str | None = Field(None, description="ISO 8601 date, YYYY-MM-DD")
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str | None = Field(None, description="ISO 4217 code")
    line_items: list[LineItem] = Field(default_factory=list)


class ExtractionOutput(BaseModel):
    data: InvoiceData
    confidence: dict[str, float]  # per field, 0..1; 0 when missing
    method: str  # llm | heuristic | spreadsheet
    model: str | None = None
    notes: list[str] = Field(default_factory=list)
    llm_error: str | None = None  # set when the LLM was tried and failed, so the fallback is visible


# JSON schema sent to the LLM (structured outputs). Every value is nullable so the
# model is never forced to invent one. Keep the number of union-type parameters
# (each _nullable) at 16 or fewer: the Claude API rejects larger schemas with a 400.
MAX_UNION_PARAMS = 16
def _nullable(t: str) -> dict:
    return {"type": [t, "null"]}


LLM_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["fields", "line_items", "notes"],
    "properties": {
        "fields": {
            "type": "object",
            "additionalProperties": False,
            "required": FIELDS,
            "properties": {
                f: {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["value", "confidence", "evidence"],
                    "properties": {
                        "value": _nullable("number") if f in ("subtotal", "tax", "total") else _nullable("string"),
                        "confidence": {"type": "string", "enum": ["high", "medium", "low", "none"]},
                        # plain string ("" when none): the API allows at most 16 union-type
                        # (nullable) parameters per schema; nullable evidence pushed us to 20
                        "evidence": {"type": "string"},
                    },
                }
                for f in FIELDS
            },
        },
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["description", "quantity", "unit_price", "amount"],
                "properties": {
                    "description": _nullable("string"),
                    "quantity": _nullable("number"),
                    "unit_price": _nullable("number"),
                    "amount": _nullable("number"),
                },
            },
        },
        "notes": {"type": "array", "items": {"type": "string"}},
    },
}
