"""Unit tests for script.py (login form parsing, result table parsing, SGPA calculation, and Excel export)."""

import json
import tempfile
import unittest
from pathlib import Path

import openpyxl
from bs4 import BeautifulSoup

import script


SAMPLE_RESULT_WITH_CREDITS = """
<html>
<body>
  <table id="tblInfo">
    <tr>
      <td>Roll No</td><td>:</td><td>22Z201</td>
      <td>Student Name</td><td>:</td><td>ARJUN KUMAR</td>
    </tr>
  </table>
  <table id="DgResult">
    <tr>
      <th>Sem</th>
      <th>Course Code</th>
      <th>Course Title</th>
      <th>Credits</th>
      <th>Grade</th>
      <th>Result</th>
    </tr>
    <tr>
      <td>5</td><td>19Z501</td><td>Computer Networks</td><td>4</td><td>S</td><td>PASS</td>
    </tr>
    <tr>
      <td>5</td><td>19Z502</td><td>Operating Systems</td><td>3</td><td>A+</td><td>PASS</td>
    </tr>
    <tr>
      <td>5</td><td>19Z503</td><td>Database Systems</td><td>3</td><td>A</td><td>PASS</td>
    </tr>
    <tr>
      <td>5</td><td>19Z510</td><td>Networks Lab</td><td>2</td><td>S</td><td>PASS</td>
    </tr>
    <tr>
      <td>5</td><td>19Z515</td><td>Mandatory Audit</td><td>0</td><td>P</td><td>PASS</td>
    </tr>
  </table>
</body>
</html>
"""

SAMPLE_RESULT_NO_CREDITS_WITH_ARREAR = """
<html>
<body>
  <span id="LblStudName">PRIYA SHARMA</span>
  <span id="LblRollNo">22Z202</span>
  <table id="gvResults">
    <tr>
      <td>Course Code</td>
      <td>Course Title</td>
      <td>Grade</td>
      <td>Result</td>
    </tr>
    <tr>
      <td>19Z501</td><td>Computer Networks</td><td>B+</td><td>PASS</td>
    </tr>
    <tr>
      <td>19Z502</td><td>Operating Systems</td><td>RA</td><td>RA</td>
    </tr>
  </table>
</body>
</html>
"""


SAMPLE_PSG_DGRESULT = """
<html>
<body>
  <span id="Title1_LblStaffName">SAMPLE STUDENT ( 25Z999 )</span>
  <table id="TABLE3">
    <tr>
      <td><span id="Label3">Name : </span><span id="Label5">SAMPLE  STUDENT</span></td>
      <td><span id="Label7">Roll No :</span> <span id="Label8">25Z999</span></td>
    </tr>
  </table>
  <table id="DgResult">
    <tr>
      <td>Sem/Trim</td><td>Course</td><td>Title</td><td>Credit Point</td><td>Mark</td><td>Result</td>
    </tr>
    <tr>
      <td>2</td><td>23G001</td><td>COMMUNICATION SKILLS</td><td>2</td><td>  9   A+</td><td>Pass</td>
    </tr>
    <tr>
      <td> </td><td>23Q213</td><td>FOUNDATIONS OF PROBLEM SOLVING</td><td>0</td><td>Completed</td><td>Pass</td>
    </tr>
    <tr>
      <td> </td><td>23Z201</td><td>TRANSFORMS AND ITS APPLICATIONS</td><td>4</td><td> 10   S </td><td>Pass</td>
    </tr>
    <tr>
      <td> </td><td>23Z202</td><td>SENSORS</td><td>4</td><td>  8   A </td><td>Pass</td>
    </tr>
  </table>
</body>
</html>
"""


class TestECampusExtractor(unittest.TestCase):
    def test_parse_actual_psg_dgresult_format(self):
        soup = BeautifulSoup(SAMPLE_PSG_DGRESULT, "html.parser")
        roll_no, name = script.extract_student_info(soup)
        self.assertEqual(roll_no, "25Z999")
        self.assertEqual(name, "SAMPLE STUDENT")

        courses = script.parse_results_table(soup)
        self.assertEqual(len(courses), 4)
        # Blank Sem/Trim cells carry forward from previous row
        self.assertTrue(all(c.semester == "2" for c in courses))
        self.assertEqual(courses[0].course_code, "23G001")
        self.assertEqual(courses[0].grade, "A+")
        self.assertEqual(courses[0].grade_point, 9.0)
        self.assertEqual(courses[2].grade, "S")
        self.assertEqual(courses[2].grade_point, 10.0)

        sgpa, total_points, total_credits = script.calculate_sgpa(courses)
        # (2*9 + 4*10 + 4*8) / (2 + 4 + 4) = 90 / 10 = 9.00
        self.assertEqual(total_credits, 10.0)
        self.assertEqual(total_points, 90.0)
        self.assertEqual(sgpa, 9.00)

    def test_parse_with_credits_and_colon_layout(self):
        soup = BeautifulSoup(SAMPLE_RESULT_WITH_CREDITS, "html.parser")
        roll_no, name = script.extract_student_info(soup)
        self.assertEqual(roll_no, "22Z201")
        self.assertEqual(name, "ARJUN KUMAR")

        courses = script.parse_results_table(soup)
        self.assertEqual(len(courses), 5)

        sgpa, total_points, total_credits = script.calculate_sgpa(courses)
        # (4*10 + 3*9 + 3*8 + 2*10) / (4 + 3 + 3 + 2) = (40 + 27 + 24 + 20) / 12 = 111 / 12 = 9.25
        self.assertEqual(total_credits, 12.0)
        self.assertEqual(total_points, 111.0)
        self.assertEqual(sgpa, 9.25)

    def test_parse_without_credits_uses_cache_and_handles_ra(self):
        soup = BeautifulSoup(SAMPLE_RESULT_NO_CREDITS_WITH_ARREAR, "html.parser")
        roll_no, name = script.extract_student_info(soup)
        self.assertEqual(roll_no, "22Z202")
        self.assertEqual(name, "PRIYA SHARMA")

        courses = script.parse_results_table(soup)
        self.assertEqual(len(courses), 2)
        self.assertIsNone(courses[0].credits)

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "credits.json"
            cache_path.write_text(json.dumps({"19Z501": 4, "19Z502": 3}), encoding="utf-8")
            script.resolve_missing_credits(courses, credits_cache_path=cache_path, interactive=False)

        sgpa, total_points, total_credits = script.calculate_sgpa(courses)
        # (4*7 + 3*0) / (4 + 3) = 28 / 7 = 4.00
        self.assertEqual(total_credits, 7.0)
        self.assertEqual(total_points, 28.0)
        self.assertEqual(sgpa, 4.00)

    def test_excel_create_append_and_upsert(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            xlsx_path = Path(tmpdir) / "results.xlsx"

            action1 = script.save_to_excel(xlsx_path, "22z201", "ARJUN KUMAR", 9.25)
            action2 = script.save_to_excel(xlsx_path, "22Z202", "PRIYA SHARMA", 4.0)
            action3 = script.save_to_excel(xlsx_path, "22Z201", "ARJUN KUMAR", 9.5)

            self.assertEqual(action1, "added")
            self.assertEqual(action2, "added")
            self.assertEqual(action3, "updated")

            wb = openpyxl.load_workbook(xlsx_path)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            self.assertEqual(
                rows,
                [
                    ("Roll No", "Name", "SGPA"),
                    ("22Z201", "ARJUN KUMAR", 9.5),
                    ("22Z202", "PRIYA SHARMA", 4.0),
                ],
            )

    def test_extract_hidden_fields(self):
        html = """
        <form id="form1" action="./" method="post">
          <input type="hidden" name="__VIEWSTATE" value="abc123" />
          <input type="hidden" name="__EVENTVALIDATION" value="xyz789" />
          <input type="text" name="txtusercheck" />
        </form>
        """
        soup = BeautifulSoup(html, "html.parser")
        fields = script.extract_hidden_fields(soup)
        self.assertEqual(fields, {"__VIEWSTATE": "abc123", "__EVENTVALIDATION": "xyz789"})

    def test_parse_roll_numbers_list_and_ranges(self):
        rolls = script.parse_roll_numbers(["25z201, 25z202", "25Z205-25Z208", "25Z202"])
        self.assertEqual(
            rolls,
            ["25Z201", "25Z202", "25Z205", "25Z206", "25Z207", "25Z208"],
        )

        rolls_short = script.parse_roll_numbers(["25Z209-211"])
        self.assertEqual(rolls_short, ["25Z209", "25Z210", "25Z211"])

    def test_load_roll_numbers_from_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            roll_file = Path(tmpdir) / "rolls.txt"
            roll_file.write_text(
                "# CSE Batch\n25Z201\n25Z202, 25Z203\n\n25Z205-25Z206 # range\n",
                encoding="utf-8",
            )
            rolls = script.load_roll_numbers_from_file(roll_file)
            self.assertEqual(rolls, ["25Z201", "25Z202", "25Z203", "25Z205", "25Z206"])

    def test_find_roll_selector_form(self):
        html = """
        <html><body>
          <form method="post" action="./FrmStaffRoll.aspx" id="Form1">
            <input type="hidden" name="__VIEWSTATE" value="vs123" />
            <a id="Title1_LkbSignOut" href="javascript:__doPostBack('Title1$LkbSignOut','')">Sign Out</a>
            <input type="text" name="txtRollNo" id="txtRollNo" />
            <input type="submit" name="btnSubmit" id="btnSubmit" value="Submit" />
          </form>
        </body></html>
        """
        soup = BeautifulSoup(html, "html.parser")
        detected = script.find_roll_selector_form(
            soup, "https://ecampus.psgtech.ac.in/studzone2/FrmStaffRoll.aspx"
        )
        self.assertIsNotNone(detected)
        post_url, roll_input, submit_kv, postback = detected
        self.assertEqual(post_url, "https://ecampus.psgtech.ac.in/studzone2/FrmStaffRoll.aspx")
        self.assertEqual(roll_input, "txtRollNo")
        self.assertEqual(submit_kv, ("btnSubmit", "Submit"))
        self.assertIsNone(postback)


if __name__ == "__main__":
    unittest.main()
