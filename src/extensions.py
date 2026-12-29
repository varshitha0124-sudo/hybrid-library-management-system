"""Shared Flask extensions.

Keeping extension instances independent from the application module prevents
models and authentication from importing the partially initialized app.
"""

from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect


db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
