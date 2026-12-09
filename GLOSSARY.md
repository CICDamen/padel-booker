# Padel Booker

Automatically books padel courts at the club on behalf of one account holder, ahead of the date the court is needed.

## Language

### What to book

**Booking Preferences**:
The single, user-editable description of what to book: start time, duration, how many days ahead, **Players**, **Skip Rules** and the **Schedule**.
_Avoid_: Settings, config, booking policy

**Deployment Config**:
Values the operator sets when deploying, such as club login, API credentials and URLs. Never edited through the UI and kept apart from **Booking Preferences**.
_Avoid_: Settings, env

**Players**:
The **Booker** plus the ordered list of **Player Candidates** filled into the remaining spots of a **Booking**.

**Booker**:
The club account holder who makes every **Booking** and always occupies the first spot.
_Avoid_: User, owner

**Player Candidate**:
A club member who may be added to a **Booking** after the **Booker**, tried in preference order.

**Blocked Player**:
A **Player Candidate** the club refuses for a given **Booking**, so another candidate is tried instead.

### When to book

**Target Date**:
The date a **Run** aims to book, a fixed number of days after the day the **Run** starts.

**Skip Rules**:
Rules in **Booking Preferences** that exclude dates from booking: **Weekend** days, specific dates, and weekdays limited to a date range. Dates that already have a **Booking** are always excluded as well.

**Weekend**:
Saturday and Sunday.
_Avoid_: Using it to include Friday

**Fallback Search**:
When the **Target Date** has no free court, looking on earlier non-skipped dates, never earlier than today.
_Avoid_: Backward search

**Schedule**:
The recurring times at which a **Run** starts automatically.

### Running

**Run**:
One attempt to make a **Booking** from a snapshot of the **Booking Preferences**, started either manually or by the **Schedule**.
_Avoid_: Job, booking request, attempt

**Dry Run**:
A **Run** that does everything up to the final confirmation and then stops, so no **Booking** is made.
_Avoid_: Test run, simulation

**Run Outcome**:
How a **Run** ended: booked, dry-run succeeded, no free court, failed, skipped (another **Run** was in progress), or missed (its **Schedule** time passed while the app was down).

**Booking**:
A confirmed court reservation at the club for a date, time range, court and **Players**.
_Avoid_: Reservation

**Court**:
One bookable padel court at the club, for example "Padel indoor 2".

**Slot**:
A free half-hour period on one **Court**. A **Booking** covers consecutive **Slots** on the same **Court**.
