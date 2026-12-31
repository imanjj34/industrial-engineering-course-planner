from datetime import datetime

from ..extensions import db


class Major(db.Model):
    """A field of study (رشته). Every major owns its own charts (one per entry year)."""

    __tablename__ = "majors"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Chart(db.Model):
    """A curriculum chart (one per major and entry year); each has its own catalog."""

    __tablename__ = "charts"
    __table_args__ = (
        # the same entry prefix (e.g. "403") may exist once in every major
        db.UniqueConstraint("major_id", "entry_prefix", name="uq_chart_major_prefix"),
    )

    id = db.Column(db.Integer, primary_key=True)
    major_id = db.Column(db.Integer, nullable=True, index=True)
    title = db.Column(db.String(200), nullable=False)
    # first three digits of the student code (e.g. "403"); used for auto-detection
    entry_prefix = db.Column(db.String(3), nullable=True)
    # elective units this chart requires; empty = the app default (22)
    elective_units = db.Column(db.Integer, nullable=True)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )


class Setting(db.Model):
    """Small key/value store for admin switches and texts (guest mode, autosave delay)."""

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


class Track(db.Model):
    """A track (گرایش) of a chart: the common terms are shared, the last terms differ."""

    __tablename__ = "tracks"
    __table_args__ = (db.UniqueConstraint("chart_id", "name", name="uq_track_chart_name"),)

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    # minimum number of specialised electives (تخصصی انتخابی) the track needs
    min_courses = db.Column(db.Integer, nullable=False, default=0)
    min_labs = db.Column(db.Integer, nullable=False, default=0)
    note = db.Column(db.Text, nullable=True)


class TrackCourse(db.Model):
    """What a course is for one track: required (اصلی) or a specialised elective.

    Courses without a row for the student's track keep the type of the courses sheet
    (for track courses that is the free elective, اختیاری).
    """

    __tablename__ = "track_courses"
    __table_args__ = (
        db.UniqueConstraint("track_id", "course_code", name="uq_track_course"),
    )

    id = db.Column(db.Integer, primary_key=True)
    chart_id = db.Column(db.Integer, nullable=False, index=True)
    track_id = db.Column(db.Integer, nullable=False, index=True)
    course_code = db.Column(db.String(7), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    term_number = db.Column(db.Integer, nullable=True)


class PreliminaryPlan(db.Model):
    """A student's preliminary registration list: course codes only, no groups."""

    __tablename__ = "preliminary_plans"

    student_code = db.Column(db.String(30), primary_key=True)
    cycle = db.Column(db.Integer, nullable=False, default=1)
    course_codes = db.Column(db.JSON, nullable=False, default=list)
    current_codes = db.Column(db.JSON, nullable=False, default=list)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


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
    current_term = db.Column(db.Integer, nullable=True)
    passed_units = db.Column(db.Integer, nullable=True)
    chart_id = db.Column(db.Integer, nullable=True)
    major_id = db.Column(db.Integer, nullable=True)
    # "مرد" | "زن": decides which gender-specific groups the planner shows
    gender = db.Column(db.String(10), nullable=True)
    # گرایش (track) inside the chart, chosen around term 5; None while undecided
    track_id = db.Column(db.Integer, nullable=True)
    # set when the welcome window was closed, so each student code sees it once
    welcomed_at = db.Column(db.DateTime, nullable=True)
    is_guest = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    # when the student last saved the profile page (UTC)
    profile_at = db.Column(db.DateTime, nullable=True)
    last_seen_at = db.Column(db.DateTime, nullable=True)


class PassedCourse(db.Model):
    __tablename__ = "passed_courses"

    student_code = db.Column(
        db.String(30), db.ForeignKey("students.student_code"), primary_key=True
    )
    # No foreign key: older rows may hold course codes that only count
    # through the equivalents sheet.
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

