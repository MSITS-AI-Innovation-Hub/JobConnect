"""
Tests for spotting two-column PDF resumes and making page pictures for the AI reader.
"""

import io

import pymupdf

from jobconnect.resumes.extract_text import extract_text_from_pdf
from jobconnect.resumes.layout import (
    black_out_contact_details,
    crossing_share,
    is_multi_column,
    page_images,
)

BODY = ("Managed the front desk, scheduled appointments, and answered patient questions "
        "about billing and insurance coverage every day.")


def _one_column(dates_on_right: bool = True) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 50
    for n in range(6):
        page.insert_text((50, y), f"Medical Receptionist {n}", fontsize=10)
        if dates_on_right:  # right-aligned dates, common in one-column resumes
            page.insert_text((470, y), "2019 - 2021", fontsize=10)
        y += 14
        page.insert_textbox(pymupdf.Rect(50, y, 560, y + 40), BODY, fontsize=10)
        y += 46
    data = doc.tobytes()
    doc.close()
    return data


def _two_column(contact: bool = False) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    left = ["SKILLS", "Scheduling", "Medical billing", "Customer service", "EDUCATION",
            "Associate of Science", "Example College", "2015"]
    right = ["EXPERIENCE", "Medical Receptionist, Example Clinic, 2019 - 2021"]
    right += [BODY[i:i + 60] for i in range(0, len(BODY), 60)] * 3
    if contact:
        right.insert(0, "jordan.example@example.com | (555) 201-3344")
    y = 50
    for row in range(max(len(left), len(right))):  # row by row across both columns
        if row < len(left):
            page.insert_text((40, y), left[row], fontsize=9)
        if row < len(right):
            page.insert_text((220, y), right[row], fontsize=9)
        y += 12
    data = doc.tobytes()
    doc.close()
    return data


def _open(data: bytes):
    return pymupdf.open(stream=data, filetype="pdf")


class TestColumnDetection:
    def test_two_column_page(self):
        with _open(_two_column()) as doc:
            assert crossing_share(doc[0]) <= 0.1
            assert is_multi_column(doc)

    def test_one_column_with_right_aligned_dates(self):
        with _open(_one_column()) as doc:
            assert crossing_share(doc[0]) > 0.5
            assert not is_multi_column(doc)

    def test_too_few_lines_to_judge(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((40, 50), "Jordan Example", fontsize=9)
        page.insert_text((300, 50), "Resume", fontsize=9)
        assert not is_multi_column(doc)
        doc.close()

    def test_extraction_reports_layout(self):
        assert extract_text_from_pdf(io.BytesIO(_two_column()))["multi_column"] is True
        assert extract_text_from_pdf(io.BytesIO(_one_column()))["multi_column"] is False


class TestPageImages:
    def test_contact_details_removed_before_picture(self):
        with _open(_two_column(contact=True)) as doc:
            page = doc[0]
            black_out_contact_details(page)
            text = page.get_text()

        assert "jordan.example@example.com" not in text
        assert "201-3344" not in text
        assert "Medical Receptionist" in text

    def test_one_png_per_page(self):
        images = page_images(_two_column(contact=True))

        assert len(images) == 1
        assert images[0].startswith(b"\x89PNG")

    def test_huge_page_picture_is_capped(self):
        doc = pymupdf.open()
        page = doc.new_page(width=7200, height=7200)
        page.insert_text((50, 50), "Large page", fontsize=40)
        data = doc.tobytes()
        doc.close()

        image = pymupdf.Pixmap(page_images(data)[0])
        assert max(image.width, image.height) <= 1600

    def test_phone_split_over_two_lines_is_blacked_out(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((50, 50), "Phone 555-201", fontsize=10)
        page.insert_text((50, 64), "3344 cell", fontsize=10)
        black_out_contact_details(page)
        text = page.get_text()
        doc.close()

        assert "555-201" not in text and "3344" not in text

    def test_stray_digit_before_a_phone_does_not_black_out_dates(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((50, 50), "Unit 1", fontsize=10)
        page.insert_text((50, 64), "662-555-1234", fontsize=10)
        page.insert_text((50, 78), "Cashier 2019 - 2021", fontsize=10)
        black_out_contact_details(page)
        text = page.get_text()
        doc.close()

        assert "662-555-1234" not in text
        assert "2019 - 2021" in text

