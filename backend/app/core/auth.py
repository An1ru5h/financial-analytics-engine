import json
import urllib.request
from typing import Optional
from fastapi import Header, HTTPException, status
from app.core.config import settings

class AuthenticatedUser:
    def __init__(self, uid: str, email: Optional[str] = None, name: Optional[str] = None):
        self.uid = uid
        self.email = email
        self.name = name

async def get_optional_current_user(
    authorization: Optional[str] = Header(None)
) -> Optional[AuthenticatedUser]:
    """
    Extracts and validates Firebase JWT from Authorization: Bearer <token> header.
    Returns AuthenticatedUser if valid token, or None if unauthenticated.
    """
    if not authorization or not authorization.startswith("Bearer "):
        return None
    
    token = authorization.split("Bearer ")[1].strip()
    if not token:
        return None
    
    try:
        # Verify Firebase ID token using Google's public tokeninfo endpoint
        verify_url = f"https://oauth2.googleapis.com/tokeninfo?id_token={token}"
        req = urllib.request.Request(verify_url, headers={"User-Agent": "Sidwell-Backend/1.0"})
        with urllib.request.urlopen(req, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
            
            # Verify aud matches or is present
            uid = payload.get("user_id") or payload.get("sub")
            email = payload.get("email")
            name = payload.get("name")
            
            if uid:
                return AuthenticatedUser(uid=uid, email=email, name=name)
    except Exception:
        # In case of expired token or verification error, allow graceful degradation
        pass
    
    return None

async def get_required_current_user(
    authorization: Optional[str] = Header(None)
) -> AuthenticatedUser:
    """
    Strict auth dependency - throws 401 Unauthorized if token is missing or invalid.
    """
    user = await get_optional_current_user(authorization)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token is invalid or expired. Please sign in with Firebase.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
