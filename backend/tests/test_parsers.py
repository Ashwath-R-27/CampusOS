"""Unit tests for all per-page HTML parsers using PII-free sanitized fixtures."""

from __future__ import annotations

import json
from pathlib import Path

from app.parsers.attendance import (
    parse_attendance_percentage,
    parse_studzone2_attendance_status,
)
from app.parsers.ca_timetable import parse_ca_test_timetable
from app.parsers.calendar_meta import build_calendar_metadata, parse_academic_schedule
from app.parsers.common import PSG_2025_GRADE_POINTS, detect_active_captcha, round_half_up
from app.parsers.courses import (
    merge_courses,
    parse_course_selection_current,
    parse_courseplan_courses,
)
from app.parsers.exam_timetable import parse_semester_exam_timetable
from app.parsers.grades import (
    merge_semester_grades,
    parse_course_selection_grades,
    parse_provisional_exam_result,
)
from app.parsers.internal_marks import merge_ca_marks, parse_ca_marks
from app.parsers.profile import (
    merge_profiles,
    parse_studzone2_profile,
    parse_studzone_profile,
)
from app.parsers.seating import parse_exam_seating
from app.parsers.timetable import parse_weekly_timetable

FIXTURES = Path(__file__).parent / "fixtures"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_profile_and_photo_parser_merges_both_portals():
    sz1, photo = parse_studzone_profile(read_fixture("sz1_profile.html"))
    sz2 = parse_studzone2_profile(read_fixture("sz2_profile.html"))

    assert photo is not None
    photo_bytes, ctype = photo
    assert ctype == "image/png"
    assert len(photo_bytes) > 24

    merged = merge_profiles("25Z000", sz1, sz2, has_photo=True)
    assert merged["status"] == "ready"
    data = merged["data"]
    assert data["name"] == "DEMO STUDENT"
    assert data["hasPhoto"] is True
    assert data["photoUrl"] == "/api/student/photo"
    assert data["semesterNumber"] == 3
    group_ids = [g["id"] for g in data["groups"]]
    assert group_ids == ["academic", "contact", "personal"]

    # Contact & personal details must be flagged sensitive for UI masking
    contact_group = next(g for g in data["groups"] if g["id"] == "contact")
    assert all(f["sensitive"] is True for f in contact_group["fields"])
    personal_group = next(g for g in data["groups"] if g["id"] == "personal")
    labels = {f["label"] for f in personal_group["fields"]}
    assert "Parent / Guardian" in labels
    assert "Address" in labels


def test_attendance_parser_populated_and_empty():
    pop = parse_attendance_percentage(
        read_fixture("sz1_attendance_populated.html"),
        course_name_map={"23Z301": "Linear Algebra", "23Z302": "COA", "23Z310": "OOP Lab"},
        fallback_roll="00X000",
    )
    assert pop["status"] == "ready"
    data = pop["data"]
    assert data["lastSyncedDate"] == "2026-12-09"
    assert data["attendanceFrom"] == "2026-07-07"
    assert data["hasPerDayRecords"] is False
    assert len(data["courses"]) == 3

    c1 = data["courses"][0]
    assert c1["courseCode"] == "23Z301"
    assert c1["courseName"] == "Linear Algebra"
    assert c1["total"] == 48
    assert c1["present"] == 41
    assert c1["exempted"] == 2
    assert c1["absent"] == 5
    assert c1["percentage"] == 85.42
    assert c1["exemptionPercentage"] == 89.58
    assert c1["medicalExemptionPercentage"] == 89.58

    c2 = data["courses"][1]
    assert c2["medicalExemptionPercentage"] == 72.92

    empty = parse_attendance_percentage(read_fixture("sz1_attendance_empty.html"), fallback_roll="00X000")
    assert empty["status"] == "not_published"
    assert empty["data"]["courses"] == []
    assert empty["message"] == "Yet to be Published"

    # All-zero rows while portal is updating must also be treated as not_published
    all_zeros_html = """
    <table id="example"><thead><tr>
      <th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th>
      <th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th>
      <th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th>
    </tr></thead><tbody>
      <tr><td>23Z301</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td></td><td></td></tr>
    </tbody></table>
    """
    zeros = parse_attendance_percentage(all_zeros_html, fallback_roll="00X000")
    assert zeros["status"] == "not_published"
    assert zeros["data"]["courses"] == []

    assert parse_studzone2_attendance_status('<span id="Message">On Process.....</span>') == "On Process....."


def test_attendance_parser_all_subjects_ddmmyyyy_exact_percentages_and_mismatch_protection():
    # 1. Server-rendered HTML with 7 subjects (> 5 pageLength, not hardcoded to 5/8/10),
    #    DD-MM-YYYY dates, and exact portal integer percentages (5/6 -> 84, 4/6 -> 67).
    full_html = """
    <html><body>
      <table class="table table-bordered" id="example">
        <thead><tr>
          <th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th>
          <th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th>
          <th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th>
        </tr></thead>
        <tbody>
          <tr><td>24CS101</td><td>5</td><td>0</td><td>0</td><td>5</td><td>100</td><td>100</td><td>100</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS102</td><td>6</td><td>0</td><td>1</td><td>5</td><td>84</td><td>84</td><td>84</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS103</td><td>6</td><td>0</td><td>2</td><td>4</td><td>67</td><td>67</td><td>67</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS104</td><td>10</td><td>2</td><td>1</td><td>7</td><td>70</td><td>90</td><td>90</td><td>07-12-2026</td><td>18-12-2026</td></tr>
          <tr><td>24CS105</td><td>8</td><td>0</td><td>1</td><td>7</td><td>88</td><td>88</td><td>88</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS106</td><td>9</td><td>1</td><td>1</td><td>7</td><td>78</td><td>89</td><td>89</td><td>07-12-2026</td><td>19-12-2026</td></tr>
          <tr><td>24CS107</td><td>12</td><td>0</td><td>0</td><td>12</td><td>100</td><td>100</td><td>100</td><td>07-12-2026</td><td>20-12-2026</td></tr>
        </tbody>
      </table>
      <script>
        $(document).ready(function () {
          $('#example').DataTable({ "searching": true, "ordering": true, "lengthMenu": [5, 10, 15, 20], "pageLength": 5 });
        });
      </script>
    </body></html>
    """
    from app.parsers.attendance import (
        extract_attendance_ajax_config,
        parse_attendance_ajax_payload,
    )

    assert extract_attendance_ajax_config(full_html) is None
    res = parse_attendance_percentage(full_html, fallback_roll="25T001")
    assert res["status"] == "ready"
    data = res["data"]
    assert data["portalTotalEntries"] == 7
    assert len(data["courses"]) == 7
    by_code = {c["courseCode"]: c for c in data["courses"]}
    assert by_code["24CS102"]["percentage"] == 84
    assert isinstance(by_code["24CS102"]["percentage"], int)
    assert by_code["24CS103"]["percentage"] == 67
    assert by_code["24CS104"]["present"] == 7
    assert by_code["24CS104"]["exempted"] == 2
    assert by_code["24CS104"]["percentage"] == 70
    assert by_code["24CS104"]["exemptionPercentage"] == 90
    assert by_code["24CS104"]["medicalExemptionPercentage"] == 90
    assert by_code["24CS104"]["attendanceFrom"] == "2026-12-07"
    assert by_code["24CS104"]["attendanceTo"] == "2026-12-18"

    # 2. Partial paginated HTML (only 5 visible rows when #example_info says 7 entries) -> ERROR, never partial!
    partial_html = """
    <html><body>
      <table id="example">
        <thead><tr>
          <th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th>
          <th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th>
          <th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th>
        </tr></thead>
        <tbody>
          <tr><td>24CS101</td><td>5</td><td>0</td><td>0</td><td>5</td><td>100</td><td>100</td><td>100</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS102</td><td>6</td><td>0</td><td>1</td><td>5</td><td>84</td><td>84</td><td>84</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS103</td><td>6</td><td>0</td><td>2</td><td>4</td><td>67</td><td>67</td><td>67</td><td>07-12-2026</td><td>20-12-2026</td></tr>
          <tr><td>24CS104</td><td>10</td><td>2</td><td>1</td><td>7</td><td>70</td><td>90</td><td>90</td><td>07-12-2026</td><td>18-12-2026</td></tr>
          <tr><td>24CS105</td><td>8</td><td>0</td><td>1</td><td>7</td><td>88</td><td>88</td><td>88</td><td>07-12-2026</td><td>20-12-2026</td></tr>
        </tbody>
      </table>
      <div class="dataTables_info" id="example_info">Showing 1 to 5 of 7 entries</div>
    </body></html>
    """
    mismatch = parse_attendance_percentage(partial_html, fallback_roll="25T001")
    assert mismatch["status"] == "error"
    assert mismatch["data"] is None
    assert "5 of 7" in (mismatch.get("message") or "")

    # 3. Malformed row inside tbody -> count mismatch reported rather than silently dropping a subject
    malformed_html = """
    <table id="example">
      <thead><tr>
        <th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th>
        <th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th>
        <th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th>
      </tr></thead>
      <tbody>
        <tr><td>24CS101</td><td>5</td><td>0</td><td>0</td><td>5</td><td>100</td><td>100</td><td>100</td><td>07-12-2026</td><td>20-12-2026</td></tr>
        <tr><td>24CS102</td><td>BAD</td><td>0</td><td>1</td><td>5</td><td>84</td><td>84</td><td>84</td><td>07-12-2026</td><td>20-12-2026</td></tr>
      </tbody>
    </table>
    """
    bad = parse_attendance_percentage(malformed_html, fallback_roll="25T001")
    assert bad["status"] == "error"
    assert bad["data"] is None
    assert "1 of 2" in (bad.get("message") or "")

    # 4. DataTables AJAX config detection + AJAX payload parsing & mismatch rejection
    ajax_page = """
    <html><body>
      <table id="example"><thead><tr>
        <th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th>
        <th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th>
        <th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th>
      </tr></thead><tbody></tbody></table>
      <script>
        $('#example').DataTable({ serverSide: true, ajax: { url: '/studzone/Attendance/GetRows', type: 'POST' }, pageLength: 5 });
      </script>
    </body></html>
    """
    cfg = extract_attendance_ajax_config(ajax_page)
    assert cfg == {"url": "/studzone/Attendance/GetRows", "method": "POST", "serverSide": True}

    ajax_ok = parse_attendance_ajax_payload(
        {
            "recordsTotal": 2,
            "data": [
                ["24CS101", "6", "0", "1", "5", "84", "84", "84", "07-12-2026", "20-12-2026"],
                ["24CS102", "6", "0", "2", "4", "67", "67", "67", "07-12-2026", "20-12-2026"],
            ],
        },
        page_html=ajax_page,
        fallback_roll="25T001",
    )
    assert ajax_ok["status"] == "ready"
    assert len(ajax_ok["data"]["courses"]) == 2
    assert ajax_ok["data"]["courses"][0]["percentage"] == 84

    ajax_partial = parse_attendance_ajax_payload(
        {
            "recordsTotal": 6,
            "data": [
                ["24CS101", "6", "0", "1", "5", "84", "84", "84", "07-12-2026", "20-12-2026"],
            ],
        },
        page_html=ajax_page,
        fallback_roll="25T001",
    )
    assert ajax_partial["status"] == "error"
    assert "1 of 6" in (ajax_partial.get("message") or "")

    # 5. Portal client fetch_attendance automatically invokes AJAX endpoint with large page size
    import threading
    from unittest.mock import MagicMock
    from app.portal.client import PortalSessions, fetch_attendance

    mock_sz1 = MagicMock()
    page_resp = MagicMock()
    page_resp.status_code = 200
    page_resp.url = "https://ecampus.psgtech.ac.in/studzone/Attendance/StudentPercentage"
    page_resp.text = ajax_page
    page_resp.headers = {}

    ajax_resp = MagicMock()
    ajax_resp.status_code = 200
    ajax_resp.url = "https://ecampus.psgtech.ac.in/studzone/Attendance/GetRows"
    ajax_resp.text = '{"recordsTotal": 2, "data": []}'
    ajax_resp.headers = {}
    ajax_resp.json.return_value = {
        "recordsTotal": 2,
        "data": [
            ["24CS101", "6", "0", "1", "5", "84", "84", "84", "07-12-2026", "20-12-2026"],
            ["24CS102", "6", "0", "2", "4", "67", "67", "67", "07-12-2026", "20-12-2026"],
        ],
    }

    mock_sz1.get.return_value = page_resp
    mock_sz1.post.return_value = ajax_resp
    sessions = PortalSessions(
        roll_number="25T001",
        sz1=mock_sz1,
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )
    fetched = fetch_attendance(sessions)
    assert fetched["status"] == "ready"
    assert len(fetched["data"]["courses"]) == 2
    assert mock_sz1.post.called
    posted_data = mock_sz1.post.call_args.kwargs["data"]
    assert int(posted_data["length"]) >= 1000


def test_courses_parser_merges_credits_and_courseplan():
    sz2 = parse_course_selection_current(read_fixture("sz2_grades.html"))
    sz1 = parse_courseplan_courses(read_fixture("sz1_courseplan.html"))

    # A form button in portal HTML alone is NOT proof of an uploaded PDF
    assert any(c["code"] == "23Z301" and c["hasCoursePlanForm"] is True for c in sz1)
    unverified = merge_courses(sz2, sz1)
    unverified_by_code = {c["code"]: c for c in unverified["data"]["courses"]}
    assert unverified_by_code["23Z301"]["hasCoursePlanPdf"] is False
    assert unverified_by_code["23Z301"]["coursePlanStatus"] == "missing"

    merged = merge_courses(
        sz2,
        sz1,
        pdf_statuses={
            "23Z301": "available",
            "23Z303": "missing",
            "23K312": "check_failed",
        },
    )

    assert merged["status"] == "ready"
    data = merged["data"]
    assert data["courseCount"] == 11
    assert data["totalCredits"] == 25
    by_code = {c["code"]: c for c in data["courses"]}
    assert by_code["23Z301"]["credits"] == 4
    assert by_code["23Z301"]["hasCoursePlanPdf"] is True
    assert by_code["23Z301"]["coursePlanStatus"] == "available"
    assert by_code["23Z303"]["credits"] == 3
    assert by_code["23Z303"]["hasCoursePlanPdf"] is False
    assert by_code["23Z303"]["coursePlanStatus"] == "missing"
    assert by_code["23Z310"]["kind"] == "lab"
    assert by_code["23K312"]["credits"] == 0
    assert by_code["23K312"]["hasCoursePlanPdf"] is False
    assert by_code["23K312"]["coursePlanStatus"] == "check_failed"


def test_weekly_timetable_parser_expands_colspans():
    res = parse_weekly_timetable(
        read_fixture("sz1_timetable.html"),
        credits_by_code={"23Z301": 4, "23Z310": 2},
    )
    assert res["status"] == "ready"
    data = res["data"]
    assert len(data["periods"]) == 8
    assert data["periods"][0]["startTime"] == "08:30"
    assert data["periods"][4]["startTime"] == "13:40"
    assert data["periods"][7]["endTime"] == "17:10"
    assert len(data["schedule"]) == 5

    mon = data["schedule"][0]
    assert mon["dayName"] == "Monday"
    assert mon["slots"] == [None, "23Z301", "23O305", "23Z304", "23Z310", "23Z310", "23Z310", "23Z310"]

    wed = data["schedule"][2]
    assert wed["slots"][0] == "TWM"
    assert data["courses"]["TWM"]["tracksAttendance"] is False
    assert data["courses"]["23Z310"]["kind"] == "lab"

    thu = data["schedule"][3]
    assert thu["slots"] == ["23Z303", "23Z315", "23Z302", "23O305", "23Z301", "23Z302", None, None]

    fri = data["schedule"][4]
    assert fri["slots"] == [None, "23Z303", "23K312", "23K312", "23Z302", "23Z304", None, None]


def test_internal_marks_parser_exact_portal_totals_and_rounding():
    reg = parse_ca_marks(read_fixture("sz1_ca_marks.html"), semester_label="Semester 3")
    oe = parse_ca_marks(read_fixture("sz1_ca_marks_oe_empty.html"), semester_label="Semester 3")
    merged = merge_ca_marks(reg, oe)

    assert merged["status"] == "ready"
    courses = {c["courseCode"]: c for c in merged["data"]["courses"]}
    assert len(courses) == 9

    # Exact Linear Algebra & Discrete Structures portal totals (44.89 and 44.54, NOT 44.88 / 44.53)
    la = courses["23Z301"]
    assert la["category"] == "theory_at"
    assert la["portalTestTotal"] == 27.3
    assert la["portalMcqTotal"] == 8.84
    assert la["portalRawTotal"] == 44.89
    assert la["portalConvertedTotal"] == 36.0
    assert la["hasPortalPending"] is False

    ds_math = courses["23Z304"]
    assert ds_math["portalMcqTotal"] == 8.84
    assert ds_math["portalRawTotal"] == 44.54
    assert ds_math["portalConvertedTotal"] == 36.0

    # 3-credit AP course
    dsa = courses["23Z303"]
    assert dsa["category"] == "theory_ap"
    assert dsa["portalRawTotal"] == 46.6
    assert dsa["portalConvertedTotal"] == 37.0
    assert any(comp["key"] == "AP" and comp["value"] == 9.5 for comp in dsa["components"])

    # Lab & CA-only courses
    assert courses["23Z310"]["category"] == "lab"
    assert courses["23Z310"]["portalConvertedTotal"] == 59.0
    assert courses["23K312"]["category"] == "ca_env"
    assert courses["23K312"]["hasEndSemesterExam"] is False
    assert courses["23Z315"]["category"] == "ca_eh"
    assert courses["23Z315"]["publishedConvertedOverride"] == 50.0

    # Other department/semester lab tables with varied headers (IR1/IR2, RECORD/VIVA) classify as lab purely from headers
    other_dept_lab_html = """
    <table class="table table-bordered">
      <thead>
        <tr><th>COURSE CODE</th><th>COURSE TITLE</th><th>IR1</th><th>IR2</th><th>VIVA</th><th>Total</th><th>Conv. Total</th></tr>
        <tr><th>Max: 20</th><th>Max: 20</th><th>Max: 10</th><th>Max: 50</th><th>Max: 50</th></tr>
      </thead>
      <tbody>
        <tr><td>24M510</td><td>CAD/CAM PRACTICAL</td><td>18</td><td>19</td><td>9</td><td>46</td><td>46</td></tr>
      </tbody>
    </table>
    """
    other_lab = parse_ca_marks(other_dept_lab_html)["data"]["courses"][0]
    assert other_lab["courseCode"] == "24M510"
    assert other_lab["category"] == "lab"


def test_internal_marks_parser_pending_stars_and_retest():
    res = parse_ca_marks(read_fixture("sz1_ca_marks_pending.html"))
    courses = {c["courseCode"]: c for c in res["data"]["courses"]}

    la = courses["23Z301"]
    assert la["hasPortalPending"] is True
    t2 = next(c for c in la["components"] if c["key"] == "T2")
    mq2 = next(c for c in la["components"] if c["key"] == "MQ2")
    assert t2["value"] is None and t2["isPending"] is True
    assert mq2["value"] is None and mq2["isPending"] is True

    coa = courses["23Z302"]
    rt = next(c for c in coa["components"] if c["key"] == "RT")
    assert rt["value"] == 29.0 and rt["isOptional"] is True
    assert coa["portalTestTotal"] == 26.95
    assert coa["portalRawTotal"] == 40.95
    assert coa["portalConvertedTotal"] == 33.0


def test_internal_marks_parser_handles_present_absent_pending_and_retest():
    res = parse_ca_marks(read_fixture("sz1_ca_marks_absent.html"))
    assert res["status"] == "ready"
    courses = {c["courseCode"]: c for c in res["data"]["courses"]}

    # 1. Absent in T1 + Present in T2 + Retest RT1 -> exact portal totals, NOT pending, NOT 0
    os_c = courses["23I303"]
    os_by_key = {c["key"]: c for c in os_c["components"]}
    assert os_by_key["T1"]["isAbsent"] is True
    assert os_by_key["T1"]["value"] is None
    assert os_by_key["T1"]["isPending"] is False
    assert os_by_key["T2"]["value"] == 21.0
    assert os_by_key["T2"]["isAbsent"] is False
    assert os_by_key["RT1"]["value"] == 20.4
    assert os_by_key["RT1"]["isOptional"] is True
    assert os_by_key["RT"]["value"] is None
    assert os_by_key["RT"]["isAbsent"] is False
    assert os_by_key["RT"]["isPending"] is False
    assert os_c["hasPortalPending"] is False
    assert os_c["portalTestTotal"] == 20.7
    assert os_c["portalRawTotal"] == 34.8
    assert os_c["portalConvertedTotal"] == 28.0

    # 2. Absent in T1 + Pending (*) in T2 and MQ2 -> T1 is absent (not pending), T2/MQ2 are pending
    net_c = courses["23I305"]
    net_by_key = {c["key"]: c for c in net_c["components"]}
    assert net_by_key["T1"]["isAbsent"] is True
    assert net_by_key["T1"]["isPending"] is False
    assert net_by_key["T1"]["value"] is None
    assert net_by_key["T2"]["isAbsent"] is False
    assert net_by_key["T2"]["isPending"] is True
    assert net_by_key["MQ2"]["isAbsent"] is False
    assert net_by_key["MQ2"]["isPending"] is True
    assert net_c["hasPortalPending"] is True

    # 3. All Present -> no absent, no pending
    sig_c = courses["23I306"]
    assert all(not c["isAbsent"] and not c["isPending"] for c in sig_c["components"])
    assert sig_c["portalConvertedTotal"] == 36.0

    # 4. 3-CA with Absent in CA1 + Present in CA2 & CA3 -> best 2 of present CAs preserved
    comp_c = courses["23Z406"]
    comp_by_key = {c["key"]: c for c in comp_c["components"]}
    assert comp_by_key["T1"]["isAbsent"] is True
    assert comp_by_key["T2"]["value"] == 26.0
    assert comp_by_key["T3"]["value"] == 28.0
    assert comp_c["hasPortalPending"] is False
    assert comp_c["portalTestTotal"] == 27.0
    assert comp_c["portalConvertedTotal"] == 36.0


def test_internal_marks_parser_three_ca_pattern_and_portal_max_scaling():
    res = parse_ca_marks(
        read_fixture("sz1_ca_marks_3ca.html"),
        semester_label="Semester 4",
        ca_pattern="3ca",
        term_key="2026-even",
    )
    assert res["status"] == "ready"
    assert res["data"]["caPattern"] == "3ca"
    assert res["data"]["termKey"] == "2026-even"

    courses = {c["courseCode"]: c for c in res["data"]["courses"]}

    os_c = courses["23Z401"]
    assert os_c["testTotalMax"] == 30
    assert os_c["mcqTotalMax"] == 10
    assert os_c["portalTestTotal"] == 27.0
    assert os_c["portalRawTotal"] == 44.5
    assert os_c["portalConvertedTotal"] == 36.0
    t_keys = [comp["key"] for comp in os_c["components"] if comp["group"] == "test" and not comp["isOptional"]]
    assert t_keys == ["T1", "T2", "T3"]

    db_c = courses["23Z402"]
    assert db_c["hasPortalPending"] is True
    assert next(c for c in db_c["components"] if c["key"] == "T3")["isPending"] is True

    cn_c = courses["23Z403"]
    pending_tests = [c["key"] for c in cn_c["components"] if c["group"] == "test" and c["isPending"]]
    assert pending_tests == ["T2", "T3"]

    # Non-30 portal maxes (CA Max: 50, Total Best 2 Max: 30) scale strictly by portal maxes:
    # Best 2 of (40, 30, 50) = (50, 40) -> (90 / 100) * 30 = 27.0; + 9 AP + 9 MQ = 45.0 -> 36/40
    algo = courses["23Z404"]
    assert algo["category"] == "theory_ap"
    assert algo["testTotalMax"] == 30
    assert next(c for c in algo["components"] if c["key"] == "T1")["max"] == 50.0
    assert algo["portalTestTotal"] == 27.0
    assert algo["portalMcqTotal"] == 9.0
    assert algo["portalRawTotal"] == 45.0
    assert algo["portalConvertedTotal"] == 36.0


def test_half_up_rounding_fixes_mq_average_bug():
    # (9 + 8.67) / 2 = 8.835 -> half-up to 2 decimals = 8.84
    mq_avg = round_half_up((9 + 8.67) / 2, 2)
    assert mq_avg == 8.84
    assert round_half_up(27.3 + 4.6 + 4.15 + mq_avg, 2) == 44.89
    assert round_half_up(26.7 + 4.0 + 5.0 + mq_avg, 2) == 44.54


def test_ca_test_timetable_and_semester_exam_timetable():
    ca = parse_ca_test_timetable(read_fixture("sz1_ca_timetable.html"))
    assert ca["status"] == "ready"
    assert len(ca["data"]) == 5
    assert ca["data"][0]["courseCode"] == "23Z301"
    assert ca["data"][0]["date"] == "2026-12-01"
    assert ca["data"][0]["slot"] == "P1"
    assert ca["data"][0]["startTime"] == "08:30"
    assert ca["data"][0]["endTime"] == "10:00"
    assert ca["data"][1]["slot"] == "P2"
    assert ca["data"][1]["startTime"] == "13:45"

    sem = parse_semester_exam_timetable(read_fixture("sz2_exam_timetable.html"))
    assert sem["status"] == "ready"
    assert len(sem["data"]) == 5
    assert sem["data"][0]["courseCode"] == "23Z301"
    assert sem["data"][0]["date"] == "2026-12-16"
    assert sem["data"][0]["slot"] == "AN"
    assert sem["data"][0]["startTime"] == "13:55"
    assert sem["data"][0]["endTime"] == "17:05"


def test_seating_parser_empty_and_populated():
    empty = parse_exam_seating(read_fixture("sz2_seating_empty.html"))
    assert empty["status"] == "not_published"
    assert empty["data"] == []

    pop = parse_exam_seating(read_fixture("sz2_seating_populated.html"))
    assert pop["status"] == "ready"
    assert len(pop["data"]) == 2
    assert pop["data"][0]["courseCode"] == "23Z301"
    assert pop["data"][0]["hall"] == "J-304"
    assert pop["data"][0]["block"] == "J Block"
    assert pop["data"][0]["floor"] == "3rd Floor"
    assert pop["data"][0]["seatNumber"] == "B-14"


def test_grades_parser_all_semesters_and_psg_2025_points():
    assert PSG_2025_GRADE_POINTS["B"] == 6.5
    assert PSG_2025_GRADE_POINTS["C+"] == 6.0
    assert PSG_2025_GRADE_POINTS["B+"] == 7.0
    assert PSG_2025_GRADE_POINTS["U"] == 0.0
    assert PSG_2025_GRADE_POINTS["SA"] == 0.0
    assert PSG_2025_GRADE_POINTS["WC"] == 0.0

    cs = parse_course_selection_grades(read_fixture("sz2_grades.html"), fallback_roll="00X000")
    prov = parse_provisional_exam_result(read_fixture("sz2_exam_result.html"))
    merged = merge_semester_grades(cs, prov, fallback_roll="00X000")

    assert merged["status"] == "ready"
    data = merged["data"]
    assert data["totalCredits"] == 43
    assert len(data["semesters"]) == 3

    sem1, sem2, sem3 = data["semesters"]
    assert sem1["semesterNumber"] == 1 and sem1["status"] == "published"
    assert sem1["gpaCredits"] == 22
    assert sem2["semesterNumber"] == 2 and sem2["status"] == "published"
    assert sem2["gpaCredits"] == 21
    assert sem3["semesterNumber"] == 3 and sem3["status"] == "not_published"
    assert len(sem3["enrolledCourses"]) == 11


def test_calendar_metadata_and_academic_schedule_ist_conversion():
    fallback = build_calendar_metadata(configured_last_working_day="2026-12-10")
    assert fallback["status"] == "not_published"
    assert fallback["data"]["lastWorkingDay"] == "2026-12-10"

    raw = json.loads(read_fixture("academic_schedule.json"))
    parsed = parse_academic_schedule(
        raw,
        semester_number=3,
        programme="Computer Science and Engineering",
        reference_date="2026-11-15",
    )
    assert parsed["status"] == "ready"
    data = parsed["data"]
    assert data["portalProvidesHolidays"] is True
    assert data["portalProvidesLastWorkingDay"] is True
    # 2026-11-29T18:30:00.000Z in IST is 2026-11-30
    assert data["lastWorkingDay"] == "2026-11-30"
    assert data["matchedPlanner"]["id"] == 33

    by_date = {h["date"]: h for h in data["holidays"]}
    assert by_date["2026-08-15"]["name"] == "Independence Day"
    assert by_date["2026-11-08"]["festivalTheme"] == "diwali"
    assert by_date["2026-12-25"]["festivalTheme"] == "christmas"
    assert by_date["2027-01-01"]["festivalTheme"] == "new-year"
    assert by_date["2027-01-15"]["festivalTheme"] == "pongal"
    assert by_date["2027-03-10"]["festivalTheme"] == "ramzan"
    assert by_date["2027-03-10"]["name"] == "Ramzan"


def test_captcha_detector_ignores_dormant_hidden_placeholder_and_flags_active():
    dormant = """
    <form><table style="visibility:hidden"><tr><td><img id="imgCaptcha" width="200"/></td></tr></table></form>
    """
    assert detect_active_captcha(dormant) == []

    active_input = '<form><input type="text" name="txtCaptcha" /><img id="imgCaptcha" src="Captcha.ashx"/></form>'
    assert len(detect_active_captcha(active_input)) >= 1

    recaptcha = '<div class="g-recaptcha" data-sitekey="abc"></div>'
    assert len(detect_active_captcha(recaptcha)) >= 1
