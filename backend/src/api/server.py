import os
import uuid
import logging
import re
from typing import List, Optional
from datetime import datetime

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, validator, HttpUrl
from dotenv import load_dotenv

# ========== STARTUP VALIDATION ==========
load_dotenv(override=True)

# Validate required environment variables exist
REQUIRED_ENV_VARS = [
    "AZURE_VI_ACCOUNT_ID",
    "AZURE_SEARCH_ENDPOINT",
    "AZURE_SEARCH_API_KEY",
    "GROQ_API_KEY"
]

for var in REQUIRED_ENV_VARS:
    if not os.getenv(var):
        raise RuntimeError(f"CRITICAL: Missing required environment variable: {var}")

# ========== TELEMETRY SETUP ==========
from backend.src.api.telemetry import setup_telemetry
try:
    setup_telemetry()
except Exception as e:
    logging.warning(f"Telemetry initialization failed (non-blocking): {e}")

# ========== WORKFLOW IMPORT ==========
from backend.src.graph.workflow import app as compliance_graph

# ========== LOGGING CONFIG ==========
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("api-server")

# ========== FASTAPI APP ==========
app = FastAPI(
    title="Brand Guardian AI API",
    description="Production-grade API for video compliance auditing",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)

# ========== SECURITY MIDDLEWARE ==========
# Trust only localhost and specific IPs in production
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["localhost", "127.0.0.1", "*.azurewebsites.net"]
)

# CORS configuration - restrict to trusted origins only
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOWED_ORIGINS", "localhost").split(","),
    allow_credentials=True,
    allow_methods=["POST", "GET"],
    allow_headers=["Content-Type"],
    max_age=3600
)
# FastAPI automatically creates:
# - Interactive docs at http://localhost:8000/docs
# - OpenAPI schema at http://localhost:8000/openapi.json


# ========== DATA MODELS WITH VALIDATION ==========

class AuditRequest(BaseModel):
    """API request model with strict validation."""
    video_url: str = Field(
        ...,
        min_length=10,
        max_length=500,
        description="Valid YouTube URL (youtu.be or youtube.com)"
    )
    
    @validator("video_url", pre=True)
    def validate_youtube_url(cls, v: str) -> str:
        """
        Validate that URL is a YouTube link.
        Prevents injection attacks and malformed URLs.
        """
        if not isinstance(v, str):
            raise ValueError("URL must be a string")
        
        v = v.strip()
        
        # Check URL format
        youtube_patterns = [
            r"^https?://(?:www\.)?youtube\.com/watch\?v=[\w-]{11}",
            r"^https?://(?:www\.)?youtu\.be/[\w-]{11}",
        ]
        
        if not any(re.match(pattern, v) for pattern in youtube_patterns):
            raise ValueError(
                "Invalid YouTube URL. Use format: "
                "https://youtube.com/watch?v=ID or https://youtu.be/ID"
            )
        
        return v
    
    class Config:
        schema_extra = {
            "example": {
                "video_url": "https://youtu.be/dT7S75eYhcQ"
            }
        }


class ComplianceIssue(BaseModel):
    """Single compliance violation with validation."""
    category: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Violation category (e.g., Misleading Claims)"
    )
    severity: str = Field(
        ...,
        regex="^(CRITICAL|WARNING|INFO)$",
        description="Severity level: CRITICAL, WARNING, or INFO"
    )
    description: str = Field(
        ...,
        min_length=10,
        max_length=1000,
        description="Detailed explanation of the violation"
    )
    
    class Config:
        schema_extra = {
            "example": {
                "category": "Misleading Claims",
                "severity": "CRITICAL",
                "description": "Absolute guarantee detected without proper qualification"
            }
        }


class AuditResponse(BaseModel):
    """API response model."""
    session_id: str = Field(..., description="Unique audit session identifier")
    video_id: str = Field(..., description="Short video identifier")
    status: str = Field(
        ...,
        regex="^(PASS|FAIL|ERROR)$",
        description="Audit result: PASS, FAIL, or ERROR"
    )
    final_report: str = Field(..., description="Executive summary of findings")
    compliance_results: List[ComplianceIssue] = Field(
        default_factory=list,
        description="List of detected violations (empty if PASS)"
    )
    timestamp: str = Field(
        default_factory=lambda: datetime.utcnow().isoformat(),
        description="ISO 8601 timestamp of audit completion"
    )
    
    class Config:
        schema_extra = {
            "example": {
                "session_id": "123e4567-e89b-12d3-a456-426614174000",
                "video_id": "vid_123e4567",
                "status": "FAIL",
                "final_report": "Video contains 2 critical violations",
                "compliance_results": [
                    {
                        "category": "Claim Validation",
                        "severity": "CRITICAL",
                        "description": "Misleading guarantee statement"
                    }
                ],
                "timestamp": "2026-05-12T07:45:00.000000"
            }
        }


# ========== STEP 7: DEFINE MAIN ENDPOINT ==========
@app.post("/audit", response_model=AuditResponse)
# ↑ @app.post = Decorator that registers this function as a POST endpoint
# ↑ "/audit" = URL path (http://localhost:8000/audit)
# ↑ response_model = Tells FastAPI to validate response matches AuditResponse

async def audit_video(request: AuditRequest):
    """
    Main API endpoint that triggers the compliance audit workflow.
    
    HTTP Method: POST
    URL: http://localhost:8000/audit
    
    Request Body:
    {
        "video_url": "https://youtu.be/abc123"
    }
    
    Response: AuditResponse object (defined above)
    
    Process:
    1. Generate unique session ID
    2. Prepare input for LangGraph workflow
    3. Invoke the graph (Indexer → Auditor)
    4. Return formatted results
    """
    
    # ========== GENERATE SESSION ID ==========
    session_id = str(uuid.uuid4())  
    # Creates unique ID like: "ce6c43bb-c71a-4f16-a377-8b493502fee2"
    
    video_id_short = f"vid_{session_id[:8]}"  
    # Takes first 8 characters: "vid_ce6c43bb"
    # Easier to reference in logs/UI than full UUID
    
    # ========== LOG INCOMING REQUEST ==========
    logger.info(f"Received Audit Request: {request.video_url} (Session: {session_id})")
    # Example output: "Received Audit Request: https://youtu.be/abc (Session: ce6c43bb...)"

    # ========== PREPARE GRAPH INPUT ==========
    initial_inputs = {
        "video_url": request.video_url,  # From the API request
        "video_id": video_id_short,      # Generated ID
        "compliance_results": [],        # Will be populated by Auditor
        "errors": []                     # Tracks any processing errors
    }

    try:
        # ========== INVOKE LANGGRAPH WORKFLOW ==========
        # This is the SAME logic from main.py - just wrapped in an API
        final_state = compliance_graph.invoke(initial_inputs)
        # ↑ Blocking call - waits for entire workflow to complete
        # ↑ Flow: START → Indexer → Auditor → END
        # ↑ Returns: Final state dictionary with all results
        
        # NOTE: In production, you'd use:
        # await compliance_graph.ainvoke(initial_inputs)
        # ↑ Async version - doesn't block the server while processing
        
        # ========== MAP GRAPH OUTPUT TO API RESPONSE ==========
        return AuditResponse(
            session_id=session_id,
            video_id=final_state.get("video_id"),  
            # .get() safely retrieves value (None if missing)
            
            status=final_state.get("final_status", "UNKNOWN"),  
            # Defaults to "UNKNOWN" if key doesn't exist
            
            final_report=final_state.get("final_report", "No report generated."),
            
            compliance_results=final_state.get("compliance_results", [])
            # Returns empty list [] if no violations
        )
        # FastAPI automatically converts this Pydantic object to JSON

    except Exception as e:
        # ========== ERROR HANDLING ==========
        logger.error(f"Audit Failed: {str(e)}")  
        # Log the error for debugging
        
        raise HTTPException(
            status_code=500,  # 500 = Internal Server Error
            detail=f"Workflow Execution Failed: {str(e)}"
            # Returns this error message to the client
        )
        # Example error response:
        # {
        #     "detail": "Workflow Execution Failed: YouTube download error"
        # }


# ========== STEP 8: HEALTH CHECK ENDPOINT ==========
@app.get("/health")
# ↑ GET request at http://localhost:8000/health
def health_check():
    """
    Simple endpoint to verify the API is running.
    
    Used by:
    - Load balancers (to check if server is alive)
    - Monitoring systems (uptime checks)
    - Developers (quick test that server started)
    
    Example usage:
    curl http://localhost:8000/health
    
    Response:
    {
        "status": "healthy",
        "service": "Brand Guardian AI"
    }
    """
    return {"status": "healthy", "service": "Brand Guardian AI"}
    # FastAPI automatically converts dict to JSON response


# ========== STEP 9: RUN INSTRUCTIONS (IN COMMENTS) ==========
'''
To execute: 
uv run uvicorn backend.src.api.server:app --reload

Command breakdown:
- uv run          = Run with UV package manager
- uvicorn         = ASGI server (like Gunicorn but async)
- backend.src.api.server:app = Python path to FastAPI app object
- --reload        = Auto-restart server when code changes (dev mode)

Server starts at: http://localhost:8000

Access points:
- API Docs:    http://localhost:8000/docs (interactive Swagger UI)
- Health:      http://localhost:8000/health
- Main API:    POST http://localhost:8000/audit
'''

'''
## How the API Works (Request Flow)
```
1. Client sends POST request:
   POST http://localhost:8000/audit
   Body: {"video_url": "https://youtu.be/abc123"}
   
2. FastAPI receives request:
   - Validates request matches AuditRequest model
   - Calls audit_video() function
   
3. audit_video() executes:
   - Generates session ID
   - Prepares initial_inputs dict
   - Calls compliance_graph.invoke()
   
4. LangGraph workflow runs:
   START → Indexer → Auditor → END
   
5. Function returns AuditResponse:
   - FastAPI validates response matches model
   - Converts Pydantic object to JSON
   - Sends HTTP response to client
   
6. Azure Monitor captures:
   - Request duration
   - HTTP status code
   - Any errors
   - Graph execution trace

'''