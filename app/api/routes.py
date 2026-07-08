from __future__ import annotations

import json
import shutil

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.core.category_registry import CategoryRegistry
from app.core.classifier import ContractClassifier
from app.core.llm import LLMClient
from app.core.parser import ContractParser
from app.core.reporting import ReportGenerator
from app.core.review import ReviewOrchestrator
from app.core.storage import ResultStore


router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


RISK_LEVEL_LABELS = {
    "high": "高风险",
    "medium": "中风险",
    "low": "低风险",
}

REVIEW_STATUS_LABELS = {
    "hit": "命中风险",
    "partial": "条款不完整",
    "no_risk": "未见明显风险",
    "insufficient": "信息不足",
    "not_applicable": "不适用",
}

RISK_LEVEL_ORDER = {
    "high": 0,
    "medium": 1,
    "low": 2,
}

REVIEW_STATUS_ORDER = {
    "hit": 0,
    "partial": 1,
    "insufficient": 2,
    "no_risk": 3,
    "not_applicable": 4,
}


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    settings = get_settings()
    registry = CategoryRegistry(settings.categories_root)
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "request": request,
            "categories": registry.list_configs(),
        },
    )


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/review")
async def review_contract(file: UploadFile = File(...)) -> RedirectResponse:
    if not file.filename or not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Only .docx files are supported in V1.")

    settings = get_settings()
    store = ResultStore(settings)
    run_dir = store.create_run_dir()
    upload_path = run_dir / file.filename

    with upload_path.open("wb") as handle:
        shutil.copyfileobj(file.file, handle)

    parser = ContractParser()
    registry = CategoryRegistry(settings.categories_root)
    llm_client = LLMClient(settings)
    classifier = ContractClassifier(registry, llm_client=llm_client)
    orchestrator = ReviewOrchestrator(llm_client=llm_client)
    reporter = ReportGenerator()

    document = parser.parse(upload_path)
    store.write_json(run_dir / "parsed_document.json", document)

    classification = await classifier.classify(document)
    store.write_json(run_dir / "classification.json", classification)

    category = registry.get(classification.category_id)
    if category is None:
        raise HTTPException(status_code=500, detail="Classified category config not found.")

    summary = await orchestrator.review(document, classification, category)
    store.write_json(run_dir / "review_summary.json", summary)

    report_path = run_dir / "review_report.docx"
    reporter.generate_docx(summary, report_path)

    return RedirectResponse(url=f"/results/{run_dir.name}", status_code=303)


@router.get("/results/{run_id}", response_class=HTMLResponse)
async def result_detail(request: Request, run_id: str) -> HTMLResponse:
    settings = get_settings()
    run_dir = settings.results_root / run_id
    if not run_dir.exists():
        raise HTTPException(status_code=404, detail="Result not found.")

    files = sorted(path.name for path in run_dir.iterdir() if path.is_file())
    classification = json.loads((run_dir / "classification.json").read_text(encoding="utf-8"))
    review_summary = json.loads((run_dir / "review_summary.json").read_text(encoding="utf-8"))
    findings = _decorate_findings(review_summary.get("findings", []))

    return templates.TemplateResponse(
        request,
        "result.html",
        {
            "request": request,
            "run_id": run_id,
            "files": files,
            "classification": classification,
            "review_summary": review_summary,
            "findings": findings,
            "risk_level_label": RISK_LEVEL_LABELS.get(review_summary.get("overall_risk_level", ""), "未评定"),
        },
    )


@router.get("/results/{run_id}/report")
async def download_report(run_id: str) -> FileResponse:
    settings = get_settings()
    report_path = settings.results_root / run_id / "review_report.docx"
    if not report_path.exists():
        raise HTTPException(status_code=404, detail="Report not found.")
    return FileResponse(
        path=report_path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=report_path.name,
    )


def _decorate_findings(findings: list[dict]) -> list[dict]:
    decorated: list[dict] = []
    for index, finding in enumerate(_sorted_findings(findings), start=1):
        item = dict(finding)
        item["display_index"] = index
        item["risk_level_label"] = RISK_LEVEL_LABELS.get(item.get("risk_level", ""), "未评定")
        item["status_label"] = REVIEW_STATUS_LABELS.get(item.get("status", ""), "待处理")
        decorated.append(item)
    return decorated


def _sorted_findings(findings: list[dict]) -> list[dict]:
    return sorted(
        findings,
        key=lambda item: (
            REVIEW_STATUS_ORDER.get(item.get("status", ""), 9),
            RISK_LEVEL_ORDER.get(item.get("risk_level", ""), 9),
            item.get("risk_point_name", ""),
        ),
    )
