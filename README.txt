FOOD BRIDGE - FOOD DONATION AND REDISTRIBUTION SYSTEM

1. Extract this ZIP into a folder named Food_Bridge.
2. Open that folder in VS Code.
3. Open Terminal in VS Code.
4. Create/activate a virtual environment (optional but recommended):
   python -m venv venv
   .\venv\Scripts\Activate.ps1
5. Install requirements:
   pip install -r requirements.txt
6. Run:
   python app.py
7. Open in your browser:
   http://127.0.0.1:5000

The SQLite database database.db is created automatically on first run.

Register three test accounts using the website:
- one Food Donor
- one NGO / Receiver
- one Volunteer

ADMIN:
For a local demo only, register a normal account, then use a SQLite database viewer
to change that user's role in the users table to 'admin'. Do not expose this demo
application publicly without proper deployment security.

Features:
- Donor can publish food donations and view their status.
- NGO can view available donations and claim them.
- Volunteer can view claimed deliveries and mark them collected/delivered.
- Admin can view users and donation statistics.

Food safety:
Only list food that is safe to consume and provide accurate use-by/pickup deadlines.
This is a student/demo application. It does not provide real-time notifications,
verified food-safety checks, or live delivery tracking.
