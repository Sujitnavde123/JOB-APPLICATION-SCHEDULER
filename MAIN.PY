from dataclasses import dataclass
from datetime import datetime
import sqlite3
import csv
import argparse
import logging
from pathlib import Path
ROOT = Path(__file__).parent
STAGES = (
    "applied",
    "shortlisted",
    "interviewed",
    "selected",
    "rejected"
)

def required(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required.")
    return value.strip()


def identifier(value, field):
    return required(value, field).upper()


@dataclass
class Candidate:
    candidate_id: str
    name: str

    def __post_init__(self):
        self.candidate_id = identifier(
            self.candidate_id, "Candidate ID")
        self.name = required(self.name, "Name")


@dataclass
class Job:
    job_id: str
    title: str

    def __post_init__(self):
        self.job_id = identifier(
            self.job_id, "Job ID")
        self.title = required(self.title, "Job title")


@dataclass
class Application:
    application_id: str
    candidate_id: str
    job_id: str
    stage: str = "applied"

    def __post_init__(self):
        self.application_id = identifier(
            self.application_id, "Application ID")
        self.candidate_id = identifier(
            self.candidate_id, "Candidate ID")
        self.job_id = identifier(
            self.job_id, "Job ID")
        self.stage = required(self.stage, "Stage").lower()

        if self.stage not in STAGES:
            raise ValueError("Invalid hiring stage.")


@dataclass
class Interview:
    application_id: str
    interviewer_id: str
    slot: str

    def __post_init__(self):
        self.application_id = identifier(
            self.application_id, "Application ID")
        self.interviewer_id = identifier(
            self.interviewer_id, "Interviewer ID")

        try:
            self.slot = datetime.strptime(
                required(self.slot, "Slot"),
                "%Y-%m-%d %H:%M"
            ).strftime("%Y-%m-%d %H:%M")

        except ValueError as exc:
            raise ValueError(
                "Enter valid date: YYYY-MM-DD HH:MM"
            ) from exc
SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    candidate_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    application_id TEXT PRIMARY KEY NOT NULL,
    candidate_id TEXT NOT NULL
        REFERENCES candidates(candidate_id),
    job_id TEXT NOT NULL
        REFERENCES jobs(job_id),
    stage TEXT NOT NULL CHECK(
        stage IN ('applied', 'shortlisted',
        'interviewed', 'selected', 'rejected')
    ),
    UNIQUE(candidate_id, job_id)
);

CREATE TABLE IF NOT EXISTS interviews (
    interview_id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL
        REFERENCES applications(application_id),
    interviewer_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    UNIQUE(interviewer_id, slot)
);
"""


class Repository:

    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(
                parents=True, exist_ok=True)

        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    def write(self, sql, params=()):
        with self.conn:
            return self.conn.execute(
                sql, params).rowcount

    def read(self, sql, params=()):
        return [
            dict(row)
            for row in self.conn.execute(sql, params)
        ]

    def add_application(self, candidate_id, job_id):
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")

            number = self.conn.execute("""
                SELECT COALESCE(
                    MAX(CAST(substr(application_id, 2)
                    AS INTEGER)), 100
                ) + 1
                FROM applications
            """).fetchone()[0]

            application_id = f"A{number}"

            self.conn.execute(
                "INSERT INTO applications VALUES (?, ?, ?, ?)",
                (application_id, candidate_id,
                 job_id, "applied")
            )

        return application_id
class Scheduler:

    def __init__(self, repo):
        self.repo = repo

    # Add Candidate
    def add_candidate(self, candidate_id, name):
        c = Candidate(candidate_id, name)

        try:
            self.repo.write(
                "INSERT INTO candidates VALUES (?, ?)",
                (c.candidate_id, c.name)
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Candidate ID already exists."
            ) from exc

    # Add Job
    def add_job(self, job_id, title):
        j = Job(job_id, title)

        try:
            self.repo.write(
                "INSERT INTO jobs VALUES (?, ?)",
                (j.job_id, j.title)
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Job ID already exists."
            ) from exc

    # Create Application
    def create_application(self, candidate_id, job_id):
        c = identifier(candidate_id, "Candidate ID")
        j = identifier(job_id, "Job ID")

        if not self.repo.read(
            "SELECT 1 FROM candidates WHERE candidate_id=?",
            (c,)
        ):
            raise ValueError("Candidate not found.")

        if not self.repo.read(
            "SELECT 1 FROM jobs WHERE job_id=?",
            (j,)
        ):
            raise ValueError("Job not found.")

        try:
            a = self.repo.add_application(c, j)
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Application already exists or record is missing."
            ) from exc

        return Application(a, c, j)

    # Move Stage
    def move_stage(self, application_id, stage):
        a = identifier(application_id, "Application ID")
        stage = required(stage, "Stage").lower()

        if stage not in STAGES:
            raise ValueError(
                "Invalid stage. Choose: " + ", ".join(STAGES))

        if not self.repo.write(
            "UPDATE applications SET stage=? WHERE application_id=?",
            (stage, a)
        ):
            raise ValueError("Application not found.")

    # Schedule Interview
    def schedule_interview(
        self, application_id, interviewer_id, slot
    ):
        i = Interview(application_id, interviewer_id, slot)

        if not self.repo.read(
            "SELECT 1 FROM applications WHERE application_id=?",
            (i.application_id,)
        ):
            raise ValueError("Application not found.")

        try:
            self.repo.write("""
                INSERT INTO interviews(
                    application_id, interviewer_id, slot
                ) VALUES (?, ?, ?)
            """, (i.application_id, i.interviewer_id, i.slot))

        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Interviewer already booked for this slot "
                "or application is missing."
            ) from exc

    # Search Candidate
    def search_candidate(self, candidate_id):
        c = identifier(candidate_id, "Candidate ID")

        return self.repo.read("""
            SELECT c.candidate_id, c.name,
                   a.application_id, j.job_id,
                   j.title, a.stage
            FROM candidates c
            LEFT JOIN applications a
                ON c.candidate_id = a.candidate_id
            LEFT JOIN jobs j
                ON a.job_id = j.job_id
            WHERE c.candidate_id = ?
            ORDER BY a.application_id
        """, (c,))

    # Display Records
    def list_records(self, kind):
        queries = {
            "candidate":
                "SELECT * FROM candidates ORDER BY candidate_id",
            "job":
                "SELECT * FROM jobs ORDER BY job_id",
            "application":
                "SELECT * FROM applications ORDER BY application_id",
            "interview":
                "SELECT * FROM interviews ORDER BY slot, interview_id"
        }

        if kind not in queries:
            raise ValueError("Invalid record type.")

        return self.repo.read(queries[kind])

    # Update Record
    def update_record(self, kind, record_id, text):
        statements = {
            "candidate":
                "UPDATE candidates SET name=? WHERE candidate_id=?",
            "job":
                "UPDATE jobs SET title=? WHERE job_id=?"
        }

        if kind not in statements:
            raise ValueError("Choose candidate or job.")

        if not self.repo.write(
            statements[kind],
            (required(text, "New value"),
             identifier(record_id, "ID"))
        ):
            raise ValueError("Record not found.")

    # Delete Record
    def delete_record(self, kind, record_id):
        statements = {
            "candidate":
                "DELETE FROM candidates WHERE candidate_id=?",
            "job":
                "DELETE FROM jobs WHERE job_id=?"
        }

        if kind not in statements:
            raise ValueError("Choose candidate or job.")

        try:
            if not self.repo.write(
                statements[kind],
                (identifier(record_id, "ID"),)
            ):
                raise ValueError("Record not found.")

        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "Cannot delete record linked to application."
            ) from exc

    # Pipeline Report
    def pipeline_report(self):
        counts = {
            row["stage"]: row["total"]
            for row in self.repo.read("""
                SELECT stage, COUNT(*) AS total
                FROM applications
                GROUP BY stage
            """)
        }

        return [
            {"stage": stage, "total": counts.get(stage, 0)}
            for stage in STAGES
        ]

    # Export CSV Report
    def export_report(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open(
            "w", newline="", encoding="utf-8"
        ) as file:
            writer = csv.DictWriter(
                file, fieldnames=["stage", "total"])
            writer.writeheader()
            writer.writerows(self.pipeline_report())

        return path
        ROOT = Path(__file__).resolve().parent

MENU = """
===== JOB APPLICATION SYSTEM =====
1. Add Candidate
2. Add Job
3. Create Application
4. Move Hiring Stage
5. Schedule Interview
6. Search Candidate
7. Display All Records
8. Update Candidate / Job
9. Delete Candidate / Job
10. Pipeline Report
11. Export CSV Report
0. Exit
"""


def display(rows):
    if not rows:
        print("No records found.")

    for row in rows:
        print(" | ".join(
            f"{key}: {value if value is not None else '-'}"
            for key, value in row.items()
        ))


def menu(service):

    while True:

        print(MENU)

        try:
            choice = input("Enter choice: ").strip()

            if choice == "1":
                service.add_candidate(
                    input("Candidate ID: "),
                    input("Name: ")
                )
                print("Candidate saved.")

            elif choice == "2":
                service.add_job(
                    input("Job ID: "),
                    input("Job Title: ")
                )
                print("Job saved.")

            elif choice == "3":
                app = service.create_application(
                    input("Candidate ID: "),
                    input("Job ID: ")
                )
                print(f"Application {app.application_id}: {app.stage}")

            elif choice == "4":
                print("Stages:", ", ".join(STAGES))
                service.move_stage(
                    input("Application ID: "),
                    input("New Stage: ")
                )
                print("Stage updated.")

            elif choice == "5":
                service.schedule_interview(
                    input("Application ID: "),
                    input("Interviewer ID: "),
                    input("Date and Time (YYYY-MM-DD HH:MM): ")
                )
                print("Interview scheduled.")

            elif choice == "6":
                display(service.search_candidate(
                    input("Candidate ID: ")
                ))

            elif choice == "7":
                for kind in (
                    "candidate", "job",
                    "application", "interview"
                ):
                    print("\n" + kind.upper())
                    display(service.list_records(kind))

            elif choice == "8":
                service.update_record(
                    input("Type (candidate/job): ").strip().lower(),
                    input("ID: "),
                    input("New name/title: ")
                )
                print("Record updated.")

            elif choice == "9":
                kind = input(
                    "Type (candidate/job): "
                ).strip().lower()

                record_id = input("ID: ")

                if input("Delete? (y/n): ").strip().lower() == "y":
                    service.delete_record(kind, record_id)
                    print("Record deleted.")

            elif choice == "10":
                rows = service.pipeline_report()
                display(rows)
                print("Total applications:",
                      sum(row["total"] for row in rows))

            elif choice == "11":
                print("Report exported:",
                      service.export_report(
                          ROOT / "data" / "pipeline_report.csv"))

            elif choice == "0":
                print("Goodbye!")
                break

            else:
                print("Invalid choice.")

        except ValueError as exc:
            print("Error:", exc)

        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        except (OSError, sqlite3.Error):
            logging.exception("Operation failed")
            print("Operation failed. Check the log.")


def main():
    parser = argparse.ArgumentParser(
        description="Job Application Scheduler")

    parser.add_argument(
        "--db",
        default=str(ROOT / "data" / "scheduler.db")
    )

    args = parser.parse_args()

    (ROOT / "data").mkdir(exist_ok=True)

    logging.basicConfig(
        filename=ROOT / "data" / "scheduler.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s"
    )

    repo = Repository(args.db)

    try:
        menu(Scheduler(repo))
    finally:
        repo.close()


if __name__ == "__main__":
    main()

