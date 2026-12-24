from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from database import auth_client

bearer = HTTPBearer(auto_error=False)

def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Authentication required")
    try:
        response = auth_client().auth.get_user(credentials.credentials)
        if response.user is None:
            raise ValueError("No user")
        return str(response.user.id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(401, "Invalid or expired access token") from exc
