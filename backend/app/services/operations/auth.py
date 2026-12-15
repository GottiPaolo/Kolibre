from datetime import timedelta
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from ... import models, database, auth as auth_module
from ...logging_utils import log_message
from .. import login_guard

def verifica_le_credenziali(form_data, db: Session, client: Optional[str] = None) -> models.User:
    """La persona per nome e password, col limite ai tentativi; 401 se non
    corrispondono, 429 durante un blocco. Comune al login che da' il JWT
    (`login_for_access_token`) e a quello del frontend che da' il token web
    (S6, `POST /api/v1/auth/web-session`)."""
    # Il limite ai tentativi (services/login_guard.py): il blocco si guarda
    # PRIMA della password, cosi' durante un blocco anche quella giusta
    # riceve 429; e un nome che non c'e' costa lo stesso bcrypt.
    # La persona si cerca prima (una query, non un bcrypt): il registro
    # scrive il nome solo se esiste.
    user = db.query(models.User).filter(models.User.username == form_data.username).first()
    login_guard.ensure_allowed(form_data.username, "login", client, known=user is not None)
    if not login_guard.check_password(form_data.password, user):
        login_guard.record_failure(form_data.username, "login", client, known=user is not None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    login_guard.record_success(form_data.username)
    return user


def login_for_access_token(form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(database.get_db),
                           client: Optional[str] = None):
    user = verifica_le_credenziali(form_data, db, client)
    access_token_expires = timedelta(minutes=auth_module.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = auth_module.create_access_token(
        data={"sub": user.username, **auth_module._chi_e(user)}, expires_delta=access_token_expires
    )
    log_message("info", "auth", f"Token issued for user: {user.username}")
    return {"access_token": access_token, "token_type": "bearer"}
