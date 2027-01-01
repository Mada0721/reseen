"""
Reseen — API Models
Pydantic schemas for request/response validation.
"""
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional, List, Any


class CaptureResponse(BaseModel):
    id: int
    timestamp: int
    app_name: Optional[str] = ""
    window_title: Optional[str] = ""
    url: Optional[str] = None
    image_path: Optional[str] = ""
    thumbnail_path: Optional[str] = ""
    ocr_text: Optional[str] = ""
    tags: Optional[Any] = []
    source: Optional[str] = "screen"
    score: Optional[float] = None


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    mode: str = Field(default="hybrid", pattern="^(text|semantic|hybrid)$")
    app_filter: Optional[str] = None
    start_ts: Optional[int] = None
    end_ts: Optional[int] = None
    limit: int = Field(default=30, ge=1, le=200)


class SearchResponse(BaseModel):
    query: str
    mode: str
    results: List[CaptureResponse]
    total: int
    elapsed_ms: float
    close_words: List[str] = []   # Not typed, but looked for: the likely words behind a mistake.


class RecallRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    start_ts: Optional[int] = None
    end_ts: Optional[int] = None
    limit: int = Field(default=30, ge=1, le=100)
    # Parts of the sentence the person removed because they were misunderstood.
    ignore: List[Literal["target", "anchor", "companion", "time", "words"]] = []


class RecallResult(CaptureResponse):
    reason: str = ""
    anchor_id: Optional[int] = None


class RecallResponse(BaseModel):
    query: str
    associative: bool
    understood: List[dict]
    words: List[str]
    message: str
    close_words: List[str] = []
    fallback: bool          # Results come from the ordinary search.
    results: List[RecallResult]
    total: int
    elapsed_ms: float


class SeenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(..., min_length=1, max_length=2048)


class SeenResponse(BaseModel):
    seen: bool
    first_ts: Optional[int] = None
    last_ts: Optional[int] = None
    count: Optional[int] = None
    project: Optional[str] = None
    video_position: Optional[int] = None


class TimelineRequest(BaseModel):
    start_ts: int
    end_ts: int
    app_filter: Optional[str] = None
    limit: int = Field(default=500, ge=1, le=2000)
    light: bool = False     # Every moment of the period, without its text.


class TimelineResponse(BaseModel):
    captures: List[CaptureResponse]
    total: int
    start_ts: int
    end_ts: int


class ClipboardEntry(BaseModel):
    id: int
    timestamp: int
    content: str
    app_name: Optional[str] = ""


class SettingsUpdate(BaseModel):
    key: str
    value: Any


class SettingsBulkUpdate(BaseModel):
    settings: dict


class PrivacyZone(BaseModel):
    id: Optional[int] = None
    type: str = Field(..., pattern="^(app|url|keyword)$")
    pattern: str


class StatusResponse(BaseModel):
    daemon_running: bool
    capture_enabled: bool
    private_mode: bool
    total_captures: int
    today_captures: int
    storage_mb: float
    embedding_available: bool
    meaning: str = "ready"   # search by meaning: ready | loading | missing | damaged (its model); words always work
    can_read: bool = True   # False: Windows has no text recognition, so nothing is captured
    last_app_name: Optional[str] = ""
    last_window_title: Optional[str] = ""
    api_version: str = "1.0.0"
    connectors: List[Any] = []
