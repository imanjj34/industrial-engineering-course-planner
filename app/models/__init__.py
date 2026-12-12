from datetime import datetime

from ..extensions import db


class Chart(db.Model):
    """A curriculum chart (one per entry year); each has its own Excel catalog."""

    __tablename__ = "charts"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    # first three digits of the student code (e.g. "403"); used for auto-detection
    entry_prefix = db.Column(db.String(3), unique=True, nullable=True)
    # units of elective courses this chart requires (None = the global default, 22)
    elective_units = db.Column(db.Integer, nullable=True)
    # elective units this chart requires; empty = the app default (22)
    elective_units = db.Column(db.Integer, nullable=True)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class Setting(db.Model):
    """Small key/value store for admin switches and texts (guest mode, help)."""

    __tablename__ = "settings"

    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="")


class Course(db.Model):
    __tablename__ = "courses"

    chart_id = db.Column(db.Integer, primary_key=True, autoincrement=False, default=1)
    code = db.Column(db.String(7), primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    total_units = db.Column(db.Integer, nullable=False)
    practical_units = db.Column(db.Integer, nullable=False, default=0)
    course_type = db.Column(db.String(20), nullable=False)
    term_number = db.Column(db.Integer, nullable=True)
    note = db.Column(db.Text, nullable=True)


class Dependency(db.Model):
    __tablename__ = "dependencies"
    __table_args__ = (
        db.UniqueConstraint(
            "chart_id", "course_code", "related_code", "type", name="uq_dependency_pair_type"
        ),
        db.CheckConstraint("type IN ('prereq', 'coreq')", name="ck_dependency_type"),
    )

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, default=1, index=True)
    course_code = db.Column(db.String(7), nullable=False)
    related_code = db.Column(db.String(7), nullable=False)
    type = db.Column(db.String(10), nullable=False)


class Offering(db.Model):
    __tablename__ = "offerings"
    __table_args__ = (
        db.UniqueConstraint(
            "chart_id", "course_code", "group_number", name="uq_offering_group"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, default=1, index=True)
    course_code = db.Column(db.String(7), nullable=False)
    group_number = db.Column(db.String(20), nullable=False)
    instructor = db.Column(db.String(200), nullable=False)
    gender = db.Column(db.String(10), nullable=True)

    sessions = db.relationship(
        "Session", backref="offering", cascade="all, delete-orphan"
    )
    exams = db.relationship("Exam", backref="offering", cascade="all, delete-orphan")


class Session(db.Model):
    __tablename__ = "sessions"
    __table_args__ = (
        db.CheckConstraint("week_parity IS NULL OR week_parity IN ('even', 'odd')"),
    )

    id = db.Column(db.Integer, primary_key=True)
    offering_id = db.Column(db.Integer, db.ForeignKey("offerings.id"), nullable=False)
    day = db.Column(db.String(20), nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    week_parity = db.Column(db.String(4), nullable=True)
    kind = db.Column(db.String(10), nullable=True)
    location = db.Column(db.String(300), nullable=True)


class Exam(db.Model):
    __tablename__ = "exams"

    id = db.Column(db.Integer, primary_key=True)
    offering_id = db.Column(db.Integer, db.ForeignKey("offerings.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    exam_type = db.Column(db.String(20), nullable=False, default="پایان‌ترم")


class Student(db.Model):
    __tablename__ = "students"

    student_code = db.Column(db.String(30), primary_key=True)
    previous_gpa = db.Column(db.Float, nullable=True)
    current_term = db.Column(db.Integer, nullable=True)
    passed_units = db.Column(db.Integer, nullable=True)
    chart_id = db.Column(db.Integer, nullable=True)
    is_guest = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    # when each kind of information was last entered (UTC), to avoid re-entering it
    transcript_at = db.Column(db.DateTime, nullable=True)
    prereg_at = db.Column(db.DateTime, nullable=True)
    profile_at = db.Column(db.DateTime, nullable=True)
    last_seen_at = db.Column(db.DateTime, nullable=True)


class PassedCourse(db.Model):
    __tablename__ = "passed_courses"

    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), primary_key=True
    )
    # No foreign key: transcripts keep old course codes that only count
    # through the equivalents sheet.
    course_code = db.Column(db.String(7), primary_key=True)


class PreRegistered(db.Model):
    __tablename__ = "pre_registered"

    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), primary_key=True
    )
    offering_id = db.Column(
        db.Integer, db.ForeignKey("offerings.id"), primary_key=True
    )


class PreRegisteredCourse(db.Model):
    __tablename__ = "pre_registered_courses"

    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), primary_key=True
    )
    course_code = db.Column(db.String(7), primary_key=True)


class DraftPlan(db.Model):
    __tablename__ = "draft_plans"

    id = db.Column(db.Integer, primary_key=True)
    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), nullable=False
    )
    name = db.Column(db.String(120), nullable=False, default="پیش‌نویس")
    plan_data = db.Column(db.JSON, nullable=False, default=list)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class CourseCondition(db.Model):
    """Special entry rule such as a minimum number of passed units or term."""

    __tablename__ = "course_conditions"

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, default=1, index=True)
    course_code = db.Column(db.String(7), nullable=False)
    kind = db.Column(db.String(20), nullable=False)  # min_units | min_term
    value = db.Column(db.Integer, nullable=False)
    mandatory = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.Text, nullable=True)


class CourseEquivalent(db.Model):
    """Old/alternative course codes that count as passing a current course.

    ``equivalent_codes`` is a single code or several joined by ``+`` (all of
    them must be passed).
    """

    __tablename__ = "course_equivalents"

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, default=1, index=True)
    course_code = db.Column(db.String(7), nullable=False)
    equivalent_codes = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(300), nullable=True)
    note = db.Column(db.String(300), nullable=True)


class CourseAlternative(db.Model):
    """Courses of one group are substitutes: passing any one is enough."""

    __tablename__ = "course_alternatives"

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, default=1, index=True)
    group_name = db.Column(db.String(200), nullable=False)
    course_code = db.Column(db.String(7), nullable=False)


class SelectedCourse(db.Model):
    """Courses the student picked and saved on the "available courses" page."""

    __tablename__ = "selected_courses"

    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), primary_key=True
    )
    course_code = db.Column(db.String(7), primary_key=True)
