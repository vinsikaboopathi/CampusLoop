import os

APP_NAME = "CampusLoop"

SECRET_KEY = os.environ.get(
    "SECRET_KEY",
    "campusloop-development-key"
)

DATABASE = os.path.join(
    os.path.dirname(__file__),
    "database",
    "campusloop.db"
)

PRIMARY_COLOR = "#4F46E5"
BACKGROUND_COLOR = "#F8FAFC"
TEXT_COLOR = "#1E293B"