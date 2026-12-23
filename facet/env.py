"""Load environment variables from the project root .env file."""

from dotenv import load_dotenv

from .paths import project_root

load_dotenv(project_root() / ".env")
