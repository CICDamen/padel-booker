"""Utility functions for the booking automation."""

import logging
import json
import os
import secrets
from pathlib import Path

from fastapi import HTTPException, Depends, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait

security = HTTPBasic()


def is_booking_enabled() -> bool:
    """
    Check if actual booking confirmation is enabled based on environment variable.

    Returns:
        bool: True if ENABLE_BOOKING environment variable is set to 'true', False otherwise
    """
    return os.environ.get("ENABLE_BOOKING", "false").lower() == "true"


def setup_driver() -> tuple[webdriver.Chrome, WebDriverWait]:
    """Sets up the Selenium driver and wait.

    Returns:
        Tuple of (driver, wait)

    Raises:
        RuntimeError: If CHROMEDRIVER_PATH is not set
    """
    chrome_options = Options()

    # Use Chrome options from environment variable if available
    chrome_opts_env = os.getenv("CHROME_OPTIONS")
    if chrome_opts_env:
        for option in chrome_opts_env.split():
            chrome_options.add_argument(option)
    else:
        # Fallback to hardcoded options
        chrome_options.add_argument("--headless")  # Run in background
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")

    # Set path to ChromeDriver from environment variable
    chrome_driver_path = os.getenv("CHROMEDRIVER_PATH")
    if not chrome_driver_path:
        raise RuntimeError("CHROMEDRIVER_PATH environment variable is not set")
    service = Service(chrome_driver_path)
    driver = webdriver.Chrome(service=service, options=chrome_options)
    wait = WebDriverWait(driver, 10)  # Wait up to 10 seconds for elements
    return driver, wait


def setup_logging(name=None) -> logging.Logger:
    """Sets up logging and returns a logger

    Args:
        name: Optional name for the logger. If None, uses the module name.
    """
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
    )
    return logging.getLogger(name or __name__)


def load_config(config_path: str | None = None) -> dict:
    """Loads configuration from a JSON file.

    Args:
        config_path: Path to the configuration file.
        Defaults to 'data/config.json' relative to project root.
    """
    try:
        if config_path is None:
            project_root = Path(__file__).parent.parent.resolve()
            config_path = project_root / "data" / "config.json"
        else:
            config_path = Path(config_path)
        with open(config_path, "r", encoding="utf-8") as file:
            return json.load(file)
    except Exception as e:
        raise RuntimeError(f"Failed to load config from {config_path}: {e}") from e


def authenticate_user(credentials: HTTPBasicCredentials = Depends(security)):
    """Authenticate user with basic auth using environment variables."""
    correct_username = os.getenv("API_USERNAME")
    correct_password = os.getenv("API_PASSWORD")

    if not correct_username or not correct_password:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="API authentication not configured - API_USERNAME and API_PASSWORD environment variables must be set",
        )

    is_correct_username = secrets.compare_digest(credentials.username, correct_username)
    is_correct_password = secrets.compare_digest(credentials.password, correct_password)

    if not (is_correct_username and is_correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return True
