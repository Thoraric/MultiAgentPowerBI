#!/usr/bin/env python3
"""
Startup script for Azure App Service
This script is called by Azure App Service to start the application
"""
import os
import sys

# Configure Python path
sys.path.insert(0, os.path.dirname(__file__))

# Run uvicorn
if __name__ == "__main__":
    import uvicorn
    
    port = int(os.environ.get("PORT", 8000))
    
    uvicorn.run(
        "src.api.main:app",
        host="0.0.0.0",
        port=port,
        log_level="info",
        access_log=True
    )
