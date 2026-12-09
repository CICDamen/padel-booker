"""Booking automation script."""
import os
import time
import re
from datetime import datetime, timedelta
from typing import Optional, Any

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    NoAlertPresentException,
)
from selenium.webdriver.support.ui import Select

from .clock import CLUB_TZ
from .utils import setup_driver, setup_logging, is_booking_enabled
from .exceptions import PlayerSelectionExhaustedError
from .navigation_strategy import DesktopNavigationStrategy


class PadelBooker:
    """Automated padel court booking system."""

    def __init__(self, logger_name: str = "padel_booker", confirm_booking: Optional[bool] = None):
        """Initialize the PadelBooker with logger and driver setup.

        Args:
            logger_name: Name for the logger
            confirm_booking: True clicks the final confirmation, False stops before it (Dry Run).
                None falls back to the ENABLE_BOOKING environment variable.
        """
        self.confirm_booking = confirm_booking
        self.found_court: Optional[str] = None
        self.logger = setup_logging(logger_name)
        self.driver, self.wait = setup_driver()
        self.navigation_strategy = DesktopNavigationStrategy()
        self.logger.info("Initialized PadelBooker")

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - cleanup driver."""
        _ = exc_type, exc_val, exc_tb  # Unused but required for context manager protocol
        if self.driver:
            self.driver.quit()

    def login(self, username: str, password: str, url: str) -> bool:
        """Logs in to the booking system."""
        try:
            self.logger.info("Logging in to %s...", url)
            self.driver.get(url)

            # Use name attributes for input fields
            self.driver.find_element(By.NAME, "username").send_keys(username)
            self.driver.find_element(By.NAME, "password").send_keys(password)
            # Find the login button within the form
            login_button = self.driver.find_element(
                By.CSS_SELECTOR, "#login-form button"
            )
            login_button.click()

            # Wait for the login form to disappear (or for a post-login element to appear)
            self.wait.until(EC.invisibility_of_element_located((By.ID, "login-form")))
            self.logger.info("Login successful")
            return True

        except (NoSuchElementException, TimeoutException) as e:
            self.logger.error("Login failed: %s", e)
            return False

    def check_availability(
        self, date: str, start_time: str, duration_hours: float
    ) -> Optional[Any]:
        """Checks the availability of a time slot with a specific start time and duration (in hours)."""
        try:
            self.logger.info(
                "Checking availability for %s at %s for %s hours",
                date,
                start_time,
                duration_hours,
            )
            self.wait.until(
                EC.presence_of_element_located((By.CLASS_NAME, "matrix-container"))
            )
            available_slots = self.driver.find_elements(
                By.CSS_SELECTOR, ".slot.normal.free"
            )
            self.logger.info("Found %d free slots on the page.", len(available_slots))

            for slot in available_slots:
                try:
                    period_div = slot.find_element(By.CLASS_NAME, "slot-period")
                    period_text = period_div.text.strip()
                    self.logger.info("Free slot: %s", period_text)
                    start, end = [t.strip() for t in period_text.split("-")]
                    if start == start_time:
                        fmt = "%H:%M"
                        start_dt = datetime.strptime(start, fmt)
                        end_dt = datetime.strptime(end, fmt)
                        duration = (end_dt - start_dt).total_seconds() / 3600
                        if abs(duration - duration_hours) < 0.01:
                            self.logger.info("Found available slot: %s", period_text)
                            return slot
                except (NoSuchElementException, TimeoutException) as e:
                    self.logger.warning("Error parsing slot: %s", e)

            self.logger.info("Desired time slot not available")
            return None
        except (NoSuchElementException, TimeoutException) as e:
            self.logger.error("Error checking availability: %s", str(e))
            return None

    def select_players(self, player_candidates: list[str]) -> list[str]:
        """Selects 3 available players from the provided list and adds them as speler 2/3/4."""
        selected = []
        used_candidates = set()

        for idx in range(2, 5):  # speler 2, 3, 4
            select_elem = self.driver.find_element(By.NAME, f"players[{idx}]")
            select = Select(select_elem)
            found = False

            for candidate in player_candidates:
                if candidate in used_candidates:
                    continue
                # Try to find an option with the candidate's name
                for option in select.options:
                    if option.text.strip() == candidate:
                        select.select_by_visible_text(candidate)
                        self.logger.info("Selected %s as speler %d", candidate, idx)
                        selected.append(candidate)
                        used_candidates.add(candidate)
                        found = True
                        break
                if found:
                    break

            if not found:
                self.logger.error(
                    "Could not find an available player for speler %d", idx
                )
                return selected

        return selected

    def make_booking(
        self, slot_element: Any, guest_details: dict[str, str]
    ) -> dict[str, Any]:
        """Makes a booking for the selected time slot."""
        try:
            self.logger.info("Making booking...")
            slot_element.click()
            self.wait.until(EC.presence_of_element_located((By.ID, "booking-form")))

            self.driver.find_element(By.ID, "guest-name").send_keys(
                guest_details["name"]
            )
            self.driver.find_element(By.ID, "email").send_keys(guest_details["email"])
            self.driver.find_element(By.ID, "phone").send_keys(guest_details["phone"])
            self.driver.find_element(By.ID, "confirm-booking").click()

            self.wait.until(
                EC.presence_of_element_located((By.CLASS_NAME, "booking-confirmed"))
            )
            confirmation_number = self.driver.find_element(
                By.CLASS_NAME, "confirmation-number"
            ).text
            self.logger.info("Booking confirmed: %s", confirmation_number)

            return {
                "status": "success",
                "confirmation_number": confirmation_number,
                "timestamp": datetime.now().isoformat(),
            }
        except (NoSuchElementException, TimeoutException) as e:
            self.logger.error("Booking failed: %s", str(e))
            return {"status": "error", "message": str(e)}

    def go_to_date(self, target_date: str):
        """Navigates to the target date (format: YYYY-MM-DD).

        Uses the appropriate navigation strategy based on device mode.
        """
        self.navigation_strategy.navigate_to_date(
            self.driver, self.wait, self.logger, target_date
        )

    def wait_for_matrix_date(self, target_date: str):
        """Waits until the matrix table is showing the correct date.

        Uses the appropriate navigation strategy based on device mode.
        """
        self.navigation_strategy.wait_for_matrix_date(
            self.driver, self.wait, self.logger, target_date
        )

    def find_consecutive_slots(self, start_time: str, duration_hours: float):
        """Finds a court with enough consecutive free slots starting at start_time to cover duration_hours."""
        available_slots = self.driver.find_elements(
            By.CSS_SELECTOR, ".slot.normal.free"
        )
        slots_by_court = {}

        # Group slots by court (using the slot's 'title' attribute)
        for slot in available_slots:
            try:
                period_div = slot.find_element(By.CLASS_NAME, "slot-period")
                period_text = period_div.text.strip()
                start, end = [t.strip() for t in period_text.split("-")]
                court = slot.get_attribute("title")  # e.g., "Padel indoor 2"
                if court not in slots_by_court:
                    slots_by_court[court] = []
                slots_by_court[court].append((start, end, slot))
            except (NoSuchElementException, ValueError, IndexError):
                continue

        fmt = "%H:%M"
        needed_minutes = int(duration_hours * 60)

        for court, slots in slots_by_court.items():
            # Sort slots by start time
            slots.sort(key=lambda x: datetime.strptime(x[0], fmt))

            for i, (start, end, slot_elem) in enumerate(slots):
                if start != start_time:
                    continue

                # Try to chain slots
                total_minutes = (
                    datetime.strptime(end, fmt) - datetime.strptime(start, fmt)
                ).seconds // 60
                j = i
                last_end = end

                while total_minutes < needed_minutes and j + 1 < len(slots):
                    next_start, next_end, _ = slots[j + 1]
                    if next_start == last_end:
                        total_minutes += (
                            datetime.strptime(next_end, fmt)
                            - datetime.strptime(next_start, fmt)
                        ).seconds // 60
                        last_end = next_end
                        j += 1
                    else:
                        break

                if total_minutes >= needed_minutes:
                    self.found_court = court
                    self.logger.info(
                        "Found consecutive slots on %s from %s to %s",
                        court,
                        start_time,
                        last_end,
                    )
                    return slot_elem, last_end

        self.logger.info("No consecutive slots found for the requested duration")
        return None, None

    def find_consecutive_slots_with_fallback(
        self,
        target_date: str,
        start_time: str,
        duration_hours: float,
        max_days_back: int = 28,
        skip_weekends: bool = True,
        skip_dates: Optional[list[str]] = None,
        conditional_skip_rules: Optional[list] = None,
    ):
        """Finds consecutive slots with fallback.

        Navigates to the latest possible valid date at or before target_date first,
        then searches backwards if no slot is found. Stops searching when the current
        runtime date (today) is reached.

        Args:
            target_date: Latest desired date to search (YYYY-MM-DD)
            start_time: Start time for the slot (HH:MM)
            duration_hours: Duration in hours
            max_days_back: Maximum number of valid days to search backward (default: 28).
            skip_weekends: If True (default), skip Saturday and Sunday.
            skip_dates: Optional list of specific dates (YYYY-MM-DD) to always skip.
            conditional_skip_rules: Optional list of rules with weekday, before_date, after_date
                fields. Each rule skips dates matching that weekday within the given date range.

        Returns:
            Tuple of (slot_element, end_time, found_date) or (None, None, None) if no slots found
        """
        target_dt = datetime.strptime(target_date, "%Y-%m-%d").date()
        today = datetime.now(CLUB_TZ).date()
        skip_dates_set = set(skip_dates) if skip_dates else set()
        rules = conditional_skip_rules or []

        def is_skipped(dt):
            if skip_weekends and dt.weekday() >= 5:  # Saturday=5, Sunday=6
                return True
            dt_str = dt.strftime("%Y-%m-%d")
            if dt_str in skip_dates_set:
                return True
            for rule in rules:
                if dt.weekday() != rule.weekday:
                    continue
                # No date conditions → always skip this weekday
                if not rule.before_date and not rule.after_date:
                    return True
                if rule.before_date and dt_str < rule.before_date:
                    return True
                if rule.after_date and dt_str >= rule.after_date:
                    return True
            return False

        # Find the latest valid date at or before target_date
        latest_valid_dt = target_dt
        while is_skipped(latest_valid_dt):
            latest_valid_dt -= timedelta(days=1)

        latest_valid_str = latest_valid_dt.strftime("%Y-%m-%d")
        self.logger.info("Navigating to latest possible date first: %s", latest_valid_str)
        self.go_to_date(latest_valid_str)
        self.wait_for_matrix_date(latest_valid_str)
        slot, end_time = self.find_consecutive_slots(start_time, duration_hours)
        if slot:
            self.logger.info("Found slot on latest possible date %s", latest_valid_str)
            return slot, end_time, latest_valid_str

        self.logger.info("No slot found on %s, searching backward...", latest_valid_str)

        # Search backward from latest_valid_dt - 1
        current_date = latest_valid_dt - timedelta(days=1)
        days_searched = 0

        while days_searched < max_days_back:
            # Stop if we've gone before today's date (into the past)
            if current_date < today:
                self.logger.info("Stopped backward search at current runtime date %s", today)
                break

            if not is_skipped(current_date):
                date_str = current_date.strftime("%Y-%m-%d")
                self.logger.info("Searching for slots on %s (backward)", date_str)

                self.go_to_date(date_str)
                self.wait_for_matrix_date(date_str)
                slot, end_time = self.find_consecutive_slots(start_time, duration_hours)

                if slot:
                    self.logger.info("Found slot on %s (backward search)", date_str)
                    return slot, end_time, date_str

                days_searched += 1

            current_date -= timedelta(days=1)

        self.logger.info("No slots found after searching %d days backward", days_searched)
        return None, None, None

    def try_booking_with_player_rotation(
        self, player_candidates: list[str], booker_first_name: str
    ):
        """Tries to make a booking by selecting players and handling blocked player errors."""
        candidates = player_candidates[:]
        blocked_players = set()
        max_attempts = int(os.getenv("MAX_BOOKING_ATTEMPTS", "2"))
        attempt_count = 0

        while len(candidates) >= 3 and attempt_count < max_attempts:
            attempt_count += 1

            # Keep track of already tried players to avoid loops
            for blocked in blocked_players:
                if blocked in candidates:
                    # Remove any players we've already identified as blocked
                    candidates = [p for p in candidates if p != blocked]

            if len(candidates) < 3:
                self.logger.error("Not enough non-blocked players available after removing: %s",
                                  ", ".join(blocked_players))
                raise PlayerSelectionExhaustedError(
                    f"Not enough players available after removing blocked players: {blocked_players}"
                )

            # Deselect and reselect players each time
            selected = self.select_players(candidates)
            if len(selected) < 3:
                self.logger.error("Not enough available players to proceed.")
                raise PlayerSelectionExhaustedError("Could not select enough players")

            # Click the 'Verder' button (use value selector for mobile/desktop compatibility)
            verder_btn = self.driver.find_element(
                By.CSS_SELECTOR, "input.button.submit[value='Verder']"
            )
            verder_btn.click()
            time.sleep(1)  # Wait for possible popup or page update

            # Try to detect alert (JS alert)
            error_text = None
            try:
                alert = self.driver.switch_to.alert
                error_text = alert.text
                alert.accept()
            except NoAlertPresentException:
                # Check for custom modal/pop-up
                try:
                    popup = self.driver.find_element(By.CLASS_NAME, "swal2-popup")
                    if popup.is_displayed():
                        error_text = popup.text
                        close_btns = popup.find_elements(By.TAG_NAME, "button")
                        for btn in close_btns:
                            if btn.is_displayed():
                                btn.click()
                                break
                except (NoSuchElementException, TimeoutException):
                    pass

            if error_text:
                self.logger.warning("Booking error popup: %s", error_text)
                m = re.search(r"\[\d+] ([^ ]+) [^ ]+ mag niet meer spelen", error_text)
                if m:
                    blocked = m.group(1)
                    self.logger.info("Blocked player detected: %s", blocked)
                    if blocked == booker_first_name:
                        self.logger.error(
                            "Booker %s is blocked. Cancelling booking attempt.",
                            booker_first_name,
                        )
                        return None

                    # Add the blocked player to the blocked set
                    blocked_players.add(blocked)

                    # Create a new candidates list without the blocked players
                    candidates = [p for p in player_candidates if p not in blocked_players]

                    # Check if we have enough players left
                    if len(candidates) < 3:
                        self.logger.error(
                            "Not enough players left after removing blocked players: %s",
                            ", ".join(blocked_players)
                        )
                        raise PlayerSelectionExhaustedError(
                            f"Not enough players available after removing blocked players: {blocked_players}"
                        )
                    continue
                else:
                    self.logger.error("Unknown booking error, aborting.")
                    return None
            else:
                # No error popup detected, proceed with final booking confirmation
                try:
                    confirm = (
                        is_booking_enabled() if self.confirm_booking is None else self.confirm_booking
                    )
                    if confirm:
                        self.logger.info("BOOKING ENABLED: Confirming actual booking")
                        confirm_btn = self.driver.find_element(
                            By.CSS_SELECTOR, "input.button.submit[value='Bevestigen']"
                        )
                        confirm_btn.click()
                        time.sleep(2)  # Wait for booking confirmation
                    else:
                        self.logger.info("BOOKING DISABLED: Skipping final confirmation (dry-run mode)")

                    self.logger.info("Players selected for booking: %s", selected)
                    # self.logger.info(f"Booking confirmed with players: {selected}")
                    return selected
                except (NoSuchElementException, TimeoutException) as e:
                    self.logger.error(
                        "Failed to find or click confirmation button: %s", e
                    )
                    return None

        # If we've exhausted our attempts or don't have enough candidates
        if attempt_count >= max_attempts:
            self.logger.error("Maximum booking attempts reached (%d)", max_attempts)
            raise PlayerSelectionExhaustedError(f"Maximum booking attempts reached ({max_attempts})")
        else:
            self.logger.error("Ran out of player candidates for booking.")
            raise PlayerSelectionExhaustedError("Not enough players available for booking")

    def book_slot(
        self, slot, end_time: str, player_candidates: list[str], booker_first_name: str
    ):
        """Books a slot by clicking it, selecting end time, and attempting booking with player rotation."""
        try:
            slot.click()
            self.wait.until(EC.presence_of_element_located((By.NAME, "players[2]")))

            # Select the end time
            end_time_select = self.driver.find_element(By.NAME, "end_time")
            for option in end_time_select.find_elements(By.TAG_NAME, "option"):
                if option.get_attribute("value") == end_time:
                    option.click()
                    break

            # Try booking with player rotation
            try:
                selected = self.try_booking_with_player_rotation(
                    player_candidates, booker_first_name
                )
                return selected
            except PlayerSelectionExhaustedError as e:
                self.logger.error("Player selection exhausted: %s", str(e))
                return None

        except (NoSuchElementException, TimeoutException) as e:
            self.logger.error("Error during slot booking: %s", e)
            return None
