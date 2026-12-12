"""
Tests for the MDES WINGS job collector (jobconnect.jobs.sources.mdes_wings).

All pages are synthetic: they copy the structure of the real WINGS pages (layout,
whitespace, nesting) with made-up companies, titles, IDs and addresses. Nothing here
touches the network; the HTTP session is a fake object.
"""

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from jobconnect.jobs import places as places_module
from jobconnect.jobs.ingest import ingest
from jobconnect.jobs.models import ACTIVE, INACTIVE
from jobconnect.jobs.places import Place, PlaceIndex
from jobconnect.jobs.repository import JobRepository
from jobconnect.jobs.sources import mdes_wings
from jobconnect.jobs.sources.base import SourceFetchError
from jobconnect.jobs.sources.fixture_source import FixtureJobSource
from jobconnect.jobs.sources.mdes_wings import (
    BASE_URL,
    EXPIRE_AFTER_DAYS,
    JOB_URL,
    LOOKUP_PATH,
    USER_AGENT,
    CollectionStore,
    CollectorStoppedError,
    MdesWingsSource,
    PoliteClient,
    collect,
    parse_detail,
    parse_results,
    to_raw_record,
)
from jobconnect.occupations import onet_loader

TODAY = date(2026, 11, 17)
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
SESSION_PATH = "/wings/spring/self-service/job-order/job-order-lookup;jsessionid=X0X0"


# -- synthetic page builders ---------------------------------------------------------------


def view_href(job_id: str) -> str:
    return (f"{SESSION_PATH}?execution=e1s2&_eventId=view&selectedId={job_id}"
            "&jobSource=JOBCENTRAL")


def page_href(number: int, step: int = 2) -> str:
    return f"{SESSION_PATH}?execution=e1s{step}&_eventId=page&page={number}"


def hours_span(hours: str, extra_class: str = "") -> str:
    icon = "glyphicon-globe" if hours == "Remote" else "glyphicon-briefcase"
    return f"""
            <span class="scheduled-hours{extra_class}">
                <strong><span class="glyphicon {icon}"></span>


                    {hours}

                </strong>
            </span>"""


def result_item(job_id: str, title_html: str, company: str, city: str, state: str,
                posted: str, openings: int = 1, hours: str = "Full-Time") -> str:
    """One <a> of the results list, shaped like the real WINGS markup."""
    plural = "Opening," if openings == 1 else "Openings,"
    hours_xs = hours_span(hours) if hours else ""
    hours_md = hours_span(hours, " pull-right") if hours else ""
    return f"""
        <a href="{view_href(job_id)}">
            <div class="search-result">
                <div class="row">
                    <div class="col-md-10">
                        <strong>
                            <span class="result-title">


                                {title_html}

                            </span>
                        </strong>
                    </div>
                    <div class="col-md-2 hidden-xs"><span class="label label-default
                        result-number">#{job_id}</span></div>
                </div>
                <div class="row">
                    <div class="col-md-10">

                            {company}

                        <span class="hidden-xs">in

                                {city},

                                {state}

                        </span>
                    </div>
                </div>
                <div class="row visible-xs">
                    <div class="col-md-12">
                        {city},
                        {state}
                    </div>
                </div>
                <div class="row visible-xs">
                    <div class="col-md-12">
                        {hours_xs}
                        <span class="label label-default result-number">#{job_id}</span>
                    </div>
                </div>
                <div class="row posted">
                    <div class="col-md-8">
                        <span class="result-posted">
                            {openings}

                                    {plural}

                                Posted on {posted}

                                 - <strong>31.3 miles away</strong>

                        </span>
                    </div>
                    <div class="col-md-4 hidden-xs">
                        {hours_md}
                    </div>
                </div>
            </div>
        </a>"""


def results_page(items, total: int, letter: str = "a", pages: int = 2, step: int = 2) -> str:
    links = "\n".join(f'<li><a href="{page_href(n, step)}">{n}</a></li>'
                      for n in range(1, pages + 1))
    return f"""<html><body>
    <form id="jobOrderLookupInfo" class="form-search"
        action="{SESSION_PATH}?execution=e1s2&amp;_eventId=search" method="post">
        <li id="jsRemoteOnly" class="alt"><label class="hidden-xs">
            <input id="remoteOnly1" name="remoteOnly" title="Remote Only" type="checkbox"/>
            Remote Only</label></li>
    </form>
    <div class="row search-sentence">
        <div class="col-md-11">
            {total} Jobs <span class="match-term">Matching the title
            <span class="search-highlight"> "{letter}" </span></span>
        </div>
    </div>
    <div id="job-matches-results">
        {"".join(items)}
    </div>
    <ul class="pagination">
        {links}
    </ul>
    </body></html>"""


def form_page() -> str:
    return f"""<html><body>
    <form id="jobOrderLookupInfo" class="form-search"
        action="{SESSION_PATH}?execution=e1s1&amp;_eventId=search" method="post">
        <input id="orderBy" name="orderBy" type="hidden" value="openDate"/>
        <input id="keyword" name="keyword" type="text" value=""/>
    </form>
    </body></html>"""


def label(name: str, help_text: str = "") -> str:
    help_html = ""
    if help_text:
        help_html = f"""
                <a class="inline-help" data-toggle="tooltip" data-placement="top"
                    title="{help_text}">
                    <span class="glyphicon glyphicon-question-sign"></span>
                </a>
                <span class="nonjs-helpMsg">{help_text}</span>"""
    return f"""
            <div class="detail-label">
                <small>{name}</small>{help_html}
            </div>"""


AGE_HELP = "Some jobs have a minimum age because of driving or insurance requirements."
TYPE_HELP = "Jobs on this site are either permanent, temporary, or seasonal."
DURATION_HELP = "The duration of this job is..."


def detail_page(job_id: str, title: str, *, company: str, source: str,
                job_type_html: str = "", occupation: str = "Registered Nurses",
                openings: str = "1", hours: str = "40", pay_html: str = "",
                license_text: str = "Not Required", age_html: str = "",
                lat: str = "32.40", lon: str = "-89.47", address_html: str = "",
                description_html: str = "") -> str:
    job_type = ""
    if job_type_html:
        job_type = label("Job Type") + f"""
            <p class="job-info">
                {job_type_html}
            </p>"""
    age = age_html or """
            <p>
                Not Available
            </p>"""
    return f"""<html><body>
    <form action="/wings/spring/self-service/job-order/job-order-lookup?execution=e2s1"
        method="post">
    <div class="row">
        <h3 id="job-title-header" class="col-md-12">
            {title}
            <br class="visible-xs" /><br class="visible-xs" />
            <a href="/wings/job/{job_id}" target="_blank">
                <span class="label label-default result-number">#{job_id}</span>
            </a>
        </h3>
    </div>
    <div class="col-xs-12 col-sm-7 col-md-7 job-descrip-area">
        {label("What do " + occupation + " do?")}
        <div class="video-wrapper"></div>
        {label("Description")}
        <p>
        <span class="embeddedHtml">
            {description_html}
        </span>
        </p>
    </div>
    <div class="row"><div class="col-md-12">
        {label("Company")}
        <p>
            <strong>
                <a href="/wings/spring/self-service/job-order/job-order-lookup?x=1">
                    {company}
                </a>
            </strong>
        </p>
        {label("Source")}
        <p>
            {source}
        </p>
        {job_type}
        {label("Occupation")}
        <p>
            <a href="/wings/spring/self-service/job-order/job-order-lookup?y=1">{occupation}</a>
        </p>
        {label("Openings Available")}
        <p>
            {openings}
        </p>
    </div></div>
    <div class="job-info-box">
        <div class="map-location">
            <div class="map-location-title">{title} (#{job_id})</div>
            <div class="map-location-latitude">{lat}</div>
            <div class="map-location-longitude">{lon}</div>
            <div class="map-location-url">{BASE_URL}/wings/job/{job_id}</div>
        </div>
        {label("Work Location")}
        <p>
            <span class="glyphicon glyphicon-map-marker"></span> <strong id="job-address">
                {address_html}
            </strong>
        </p>
    </div>
    <div class="job-info-box">
        {label("Work Hours Per Week")}
        <p>
            {hours}
        </p>
        {label("Pay Range")}
        <p>
            {pay_html}
        </p>
        {label("Tips")}
        <p>
            No
        </p>
        {label("Driver's License")}
        <p>
            {license_text}
        </p>
        {label("Minimum Age", AGE_HELP)}
        {age}
        {label("Tools")}
    </div>
    </form>
    </body></html>"""


def description_divs(number: str, short_html: str, full_html: str) -> str:
    return f"""
        <div id="short-job-descr{number}">
            {short_html}
            </br>
            <a class="btn-default btn-xs more-less-toggler" data-hide="short-job-descr{number}"
                data-show="full-job-descr{number}" href="#">... See All</a>
        </div>
        <div class="longer-text" style="display:none;" id="full-job-descr{number}">
            {full_html}
            </br>
            <a class="btn-default btn-xs more-less-toggler" data-hide="full-job-descr{number}"
                data-show="short-job-descr{number}" href="#">Show Less Text</a>
        </div>"""


MDES_DESCRIPTION = description_divs(
    "123",
    "<div><div>Location: Example Health Center, Forest</div><div>Night shift RN for the "
    "medical floor and patient ca</div></div>",
    """<div>
<div>Location: Example Health Center, Forest</div>
<div>Night shift RN for the medical floor and patient care.</div>
<br />
<div>Duties</div>
<ul>
<li>Monitor patient conditions</li>
<li>Give medications as ordered</li>
</ul>
</div>""",
)

MDES_DETAIL = detail_page(
    "900001", "RN Night Shift", company="Example Health Center", source="MDES",
    job_type_html=f"""Full-Time
                -
                Permanent
                <a class="inline-help" data-toggle="tooltip" title="{TYPE_HELP}">
                    <span class="glyphicon glyphicon-question-sign"></span>
                </a>
                <span class="nonjs-helpMsg">{TYPE_HELP}</span>
                -
                More than 150 days
                <a class="inline-help" data-toggle="tooltip" title="{DURATION_HELP}">
                    <span class="glyphicon glyphicon-question-sign"></span>
                </a>
                <span class="nonjs-helpMsg">{DURATION_HELP}</span>""",
    pay_html="""Min:<strong>
                $0.00
</strong>
                <span class="label label-info">per
                    Hour
</span>""",
    lat="32.36", lon="-89.47",
    address_html="""100 Example Street
                <br />
                Forest,
                Mississippi
                39074
                </br>
                United States""",
    description_html=MDES_DESCRIPTION,
)

NLX_DETAIL = detail_page(
    "NLX900000001", "Nursing Quality Reviewer", company="Example Regional Medical",
    source="NLX", hours="Not Available",
    lat="31.56", lon="-91.40",
    address_html="""Natchez,
                <br />
                39120
                </br>
                USA""",
    description_html=description_divs(
        "-456",
        "<p>Coordinate quality reviews for the nursing units and repor</p>",
        "<p>Coordinate quality reviews for the nursing units and report results.</p>"
        "<p>Requires an active RN license.</p>",
    ),
)

SPB_DETAIL = detail_page(
    "SPB9000001", "Charge Nurse Supervisor", company="Example State Agency Listing", source="SPB",
    job_type_html="Full-Time - Permanent", hours="Not Available",
    pay_html="""Min:<strong>
                $65,774.75
</strong>
                Max:<strong>
                $115,595.00
</strong>""",
    lat="32.28", lon="-89.92",
    address_html="""
                </br>
                us""",
)


# -- parse_results ---------------------------------------------------------------------------


@pytest.fixture
def results():
    items = [
        result_item("NLX900000001",
                    '<span class="search-highlight">A</span>ssistant Store Supervisor',
                    "Example Dollar Store", "Morton", "MS", "11/17/2026", 1, "Part-Time"),
        result_item("900001", 'Progr <span class="search-highlight">a</span>m Coordinator',
                    "Example Health Center", "Forest", "MS", "11/16/2026", 3, "Full-Time"),
        result_item("NLX900000002", "Claims Review Specialist", "Example Benefits Co",
                    "Jackson", "MS", "11/05/2026", 1, "Remote"),
    ]
    return parse_results(results_page(items, total=8452))


class TestParseResults:
    def test_ids_and_total(self, results):
        jobs, total = results

        assert [j.job_id for j in jobs] == ["NLX900000001", "900001", "NLX900000002"]
        assert total == 8452

    def test_leading_highlight_does_not_split_word(self, results):
        assert results[0][0].title == "Assistant Store Supervisor"

    def test_mid_word_highlight_after_whitespace(self, results):
        # The real page has whitespace before a mid-word highlight, so the listed title
        # can come out split; to_raw_record prefers the detail title (tested below)
        assert results[0][1].title in ("Program Coordinator", "Progr am Coordinator")

    def test_company_and_place(self, results):
        first = results[0][0]

        assert first.company == "Example Dollar Store"
        assert (first.city, first.state) == ("Morton", "MS")

    def test_posted_openings_hours(self, results):
        first, second, _ = results[0]

        assert first.posted == "2026-11-17"
        assert second.posted == "2026-11-16"
        assert (first.openings, second.openings) == (1, 3)
        assert (first.hours, second.hours) == ("Part-Time", "Full-Time")

    def test_remote_flag(self, results):
        jobs = results[0]

        assert [j.remote for j in jobs] == [False, False, True]
        assert jobs[2].hours == "Remote"

    def test_remote_only_filter_text_outside_results_is_ignored(self, results):
        # The page's "Remote Only" checkbox is outside the job links
        assert results[0][0].remote is False

    def test_title_with_word_remote_is_not_a_remote_job(self):
        item = result_item("NLX900000003", "Remote Sensing Technician", "Example Survey Co",
                           "Starkville", "MS", "11/17/2026", 1, "Full-Time")

        jobs, _ = parse_results(results_page([item], total=1))

        assert jobs[0].remote is False

    def test_page_without_results(self):
        jobs, total = parse_results("<html><body><p>No jobs</p></body></html>")

        assert jobs == []
        assert total is None


# -- parse_detail ----------------------------------------------------------------------------


class TestParseDetailMdes:
    @pytest.fixture
    def detail(self):
        return parse_detail(MDES_DETAIL)

    def test_title_without_id(self, detail):
        assert detail.title == "RN Night Shift"

    def test_labeled_fields(self, detail):
        assert detail.company == "Example Health Center"
        assert detail.source == "MDES"
        assert detail.occupation == "Registered Nurses"
        assert detail.openings == 1
        assert detail.hours_per_week == "40"
        assert detail.drivers_license == "Not Required"

    def test_job_type_drops_help_text(self, detail):
        assert detail.job_type == "Full-Time - Permanent"

    def test_zero_pay_means_none(self, detail):
        assert (detail.pay_min, detail.pay_max, detail.pay_unit) == (None, None, "Hour")

    def test_map_point(self, detail):
        assert (detail.latitude, detail.longitude) == (32.36, -89.47)

    def test_address_lines(self, detail):
        # Source line breaks are folded; <br> ends a line ("</br>" does not)
        assert detail.address[0] == "100 Example Street"
        assert detail.address[1].startswith("Forest, Mississippi 39074")
        assert detail.address[-1].endswith("United States")

    def test_minimum_age_not_available(self, detail):
        assert detail.minimum_age is None

    def test_full_description_with_list_items(self, detail):
        text = detail.description

        assert text.startswith("Location: Example Health Center, Forest")
        assert "patient care." in text  # the full text, not the cut-off short one
        assert "patient ca\n" not in text
        lines = [line for line in text.split("\n") if line]
        assert lines[1:5] == ["Night shift RN for the medical floor and patient care.",
                              "Duties", "- Monitor patient conditions",
                              "- Give medications as ordered"]
        assert "\n\n\n" not in text  # at most one blank line in a row

    def test_description_has_no_toggle_text(self, detail):
        assert "Show Less Text" not in detail.description
        assert detail.description.endswith("- Give medications as ordered")


class TestParseDetailNlx:
    @pytest.fixture
    def detail(self):
        return parse_detail(NLX_DETAIL)

    def test_fields(self, detail):
        assert detail.title == "Nursing Quality Reviewer"
        assert detail.company == "Example Regional Medical"
        assert detail.source == "NLX"
        assert detail.job_type is None  # NLX pages have no Job Type
        assert detail.hours_per_week == "Not Available"
        assert detail.address == ["Natchez,", "39120 USA"]
        assert (detail.pay_min, detail.pay_max, detail.pay_unit) == (None, None, None)

    def test_description_paragraphs(self, detail):
        assert detail.description.startswith(
            "Coordinate quality reviews for the nursing units and report results.\n"
            "Requires an active RN license."
        )


class TestParseDetailSpb:
    @pytest.fixture
    def detail(self):
        return parse_detail(SPB_DETAIL)

    def test_empty_description_is_none(self, detail):
        assert detail.description is None

    def test_pay_min_max_without_unit(self, detail):
        assert detail.pay_min == 65774.75
        assert detail.pay_max == 115595.0
        assert detail.pay_unit is None

    def test_only_map_point_and_us_address(self, detail):
        assert (detail.latitude, detail.longitude) == (32.28, -89.92)
        assert detail.address == ["us"]

    def test_fields(self, detail):
        assert detail.title == "Charge Nurse Supervisor"
        assert detail.source == "SPB"
        assert detail.job_type == "Full-Time - Permanent"
        assert detail.openings == 1


class TestMinimumAge:
    def test_drivers_license_required(self):
        page = detail_page("900003", "Delivery Driver", company="Example Freight",
                           source="MDES", license_text="Required")

        assert parse_detail(page).drivers_license == "Required"

    def test_value_without_help_text_in_label(self):
        page = f"""<html><body>
            <div class="detail-label"><small>Minimum Age</small></div>
            <p>
                {AGE_HELP}
                18
            </p></body></html>"""

        assert parse_detail(page).minimum_age == "18"

    def test_number_after_label_with_help_text(self):
        page = detail_page("900002", "Delivery Driver", company="Example Freight",
                           source="MDES", age_html="<p>\n    18\n</p>")

        assert parse_detail(page).minimum_age == "18"


# -- to_raw_record ---------------------------------------------------------------------------


def stored(job_id="900001", listed=None, detail=None) -> dict:
    listed_fields = {"job_id": job_id, "title": "Listed Title", "company": "Listed Co",
                     "city": None, "state": None, "posted": "2026-11-16", "openings": 1,
                     "hours": None, "remote": False}
    listed_fields.update(listed or {})
    detail_fields = {"title": None, "company": None, "source": "MDES", "job_type": None,
                     "occupation": None, "openings": None, "latitude": None,
                     "longitude": None, "address": [], "hours_per_week": None,
                     "pay_min": None, "pay_max": None, "pay_unit": None,
                     "drivers_license": None, "minimum_age": None, "description": None}
    detail_fields.update(detail or {})
    return {"job_id": job_id, "listed": listed_fields, "detail": detail_fields,
            "collected_at": NOW.isoformat()}


@pytest.fixture
def no_catalog(monkeypatch):
    """O*NET lookups find nothing, so tests do not depend on data/onet."""
    monkeypatch.setattr(mdes_wings, "_occupation_code", lambda title: None)


SMALL_PLACES = PlaceIndex({"forest": Place("Forest", 32.359838, -89.475908),
                           "jackson": Place("Jackson", 32.2988, -90.1848)}, {})


@pytest.mark.usefixtures("no_catalog")
class TestToRawRecord:
    def test_location_from_listing(self):
        raw = to_raw_record(stored(listed={"city": "Starkville", "state": "MS"}))

        assert raw["location"] == "Starkville, MS"

    def test_state_name_becomes_code(self):
        raw = to_raw_record(stored(listed={"city": "Tupelo", "state": "Mississippi"}))

        assert raw["location"] == "Tupelo, MS"

    def test_location_from_address_line(self):
        record = stored(detail={"address": ["100 Example Street", "Forest, Mississippi 39074",
                                            "United States"]})

        assert to_raw_record(record)["location"] == "Forest, MS"

    def test_location_from_parsed_address_without_places(self):
        record = stored(detail={"address": parse_detail(MDES_DETAIL).address})

        assert to_raw_record(record)["location"] == "Forest, MS"

    def test_location_from_map_point(self):
        record = stored(detail={"address": ["us"], "latitude": 32.36, "longitude": -89.47})

        assert to_raw_record(record, SMALL_PLACES)["location"] == "Forest, MS"
        assert to_raw_record(record)["location"] is None  # no place table

    def test_map_point_far_from_any_town(self):
        record = stored(detail={"latitude": 34.9, "longitude": -88.2})

        assert to_raw_record(record, SMALL_PLACES)["location"] is None

    def test_work_at_home_is_remote(self):
        record = stored(listed={"city": "Work At Home", "state": "MS"},
                        detail={"latitude": 32.30, "longitude": -90.18})
        raw = to_raw_record(record, SMALL_PLACES)

        assert raw["remote_type"] == "remote"
        assert raw["location"] == "Jackson, MS"

    def test_remote_listing(self):
        raw = to_raw_record(stored(listed={"remote": True, "city": "Jackson", "state": "MS"}))

        assert raw["remote_type"] == "remote"

    def test_on_site_job(self):
        assert to_raw_record(stored())["remote_type"] is None

    @pytest.mark.parametrize("job_type, hours, expected", [
        ("Full-Time - Permanent", None, "full-time"),
        ("Part-Time - Temporary", None, "part-time"),
        ("Seasonal", None, "temporary"),
        ("Temporary", None, "temporary"),
        (None, "Part-Time", "part-time"),
        ("Both Full-Time and Part-Time - Permanent", None, "full-or-part-time"),
        (None, "Both Full-Time and Part-Time", "full-or-part-time"),
        (None, "Full-Time", "full-time"),
        (None, "Remote", None),
        (None, None, None),
    ])
    def test_employment_type(self, job_type, hours, expected):
        record = stored(listed={"hours": hours}, detail={"job_type": job_type})

        assert to_raw_record(record)["employment_type"] == expected

    def test_detail_title_and_company_preferred(self):
        record = stored(listed={"title": "Progr am Coordinator", "company": "Listed Co"},
                        detail={"title": "Program Coordinator",
                                "company": "Example Health Center"})
        raw = to_raw_record(record)

        assert raw["title"] == "Program Coordinator"
        assert raw["company"] == "Example Health Center"

    def test_listing_fills_missing_detail(self):
        raw = to_raw_record(stored())

        assert (raw["title"], raw["company"]) == ("Listed Title", "Listed Co")

    def test_requirements_text(self):
        record = stored(detail={"occupation": "Registered Nurses", "pay_min": 18.5,
                                "pay_max": 22.0, "pay_unit": "Hour", "hours_per_week": "40",
                                "drivers_license": "Required", "minimum_age": "18"})

        assert to_raw_record(record)["requirements"] == (
            "Occupation: Registered Nurses\n"
            "Pay: $18.50 to $22.00 per hour\n"
            "Work hours per week: 40\n"
            "Driver's license required.\n"
            "Minimum age: 18"
        )

    def test_requirements_partial(self):
        record = stored(detail={"pay_max": 65774.75, "hours_per_week": "Not Available",
                                "drivers_license": "Not Required"})

        assert to_raw_record(record)["requirements"] == "Pay: $65,774.75"

    def test_no_requirements(self):
        assert to_raw_record(stored())["requirements"] is None

    def test_links_dates_and_flags(self):
        raw = to_raw_record(stored(job_id="SPB9000001",
                                   detail={"description": "Lead a nursing team."}))

        assert raw["source_job_id"] == "SPB9000001"
        assert raw["apply_url"] == "https://wings.mdes.ms.gov/wings/job/SPB9000001"
        assert raw["posted_at"] == "2026-11-16T00:00:00+00:00"
        assert raw["expires_at"] == "2026-12-31T00:00:00+00:00"
        assert EXPIRE_AFTER_DAYS == 45
        assert raw["description"] == "Lead a nursing team."
        assert raw["is_synthetic"] is False

    def test_no_posted_date(self):
        raw = to_raw_record(stored(listed={"posted": None}))

        assert raw["posted_at"] is None
        assert raw["expires_at"] is None


class FakeOccupation:
    def __init__(self, code, title):
        self.code = code
        self.title = title


class FakeCatalog:
    def __init__(self, *occupations):
        self.occupations = {o.code: o for o in occupations}


class TestOccupationCode:
    def test_soc_code_from_occupation_title(self, monkeypatch):
        catalog = FakeCatalog(FakeOccupation("29-1141.01", "Registered Nurses"),
                              FakeOccupation("29-1141.00", "Registered Nurses"),
                              FakeOccupation("29-2061.00", "Licensed Practical Nurses"))
        monkeypatch.setattr(onet_loader, "get_catalog", lambda: catalog)
        record = stored(detail={"occupation": "registered nurses "})

        assert to_raw_record(record)["soc_code"] == "29-1141.00"

    def test_only_detailed_codes_match(self, monkeypatch):
        catalog = FakeCatalog(FakeOccupation("29-1141.03", "Critical Care Nurses"))
        monkeypatch.setattr(onet_loader, "get_catalog", lambda: catalog)

        assert mdes_wings._occupation_code("Critical Care Nurses") is None

    def test_missing_catalog_gives_none(self, monkeypatch):
        def missing():
            raise onet_loader.CatalogNotFoundError("not downloaded")

        monkeypatch.setattr(onet_loader, "get_catalog", missing)

        assert mdes_wings._occupation_code("Registered Nurses") is None

    def test_older_occupation_names(self, monkeypatch):
        monkeypatch.setattr(onet_loader, "get_catalog", lambda: FakeCatalog())

        assert mdes_wings._occupation_code("Software Developers, Applications") == "15-1252.00"
        assert mdes_wings._occupation_code("stock clerks and order fillers") == "53-7065.00"
        assert mdes_wings._occupation_code("Occupation Unknown") is None

    def test_older_names_are_real_codes(self):
        """Every replacement code is a detailed occupation in the O*NET release used here."""
        catalog_file = (Path(__file__).parent.parent / "data" / "onet" / "31.0"
                        / "occupation_data.csv")
        if not catalog_file.exists():
            pytest.skip("O*NET catalog not downloaded")
        codes = {line.split(",", 1)[0] for line in catalog_file.read_text().splitlines()}
        assert set(mdes_wings.OLDER_OCCUPATION_CODES.values()) <= codes

    def test_no_occupation(self):
        assert mdes_wings._occupation_code(None) is None
        assert mdes_wings._occupation_code("") is None


# -- PoliteClient -----------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code=200, text="<html><body>ok</body></html>"):
        self.status_code = status_code
        self.text = text


class FakeCookies:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1


class FakeSession:
    """Answers requests from a handler; records every call."""

    def __init__(self, handler=None):
        self.headers = {}
        self.cookies = FakeCookies()
        self.calls = []
        self.handler = handler or (lambda method, url, data: FakeResponse())

    def request(self, method, url, data=None, timeout=None):
        self.calls.append((method, url, data))
        result = self.handler(method, url, data)
        if isinstance(result, Exception):
            raise result
        return result


class TestPoliteClient:
    def test_sets_user_agent(self):
        session = FakeSession()
        PoliteClient(session=session, sleep=lambda s: None)

        assert session.headers["User-Agent"] == USER_AGENT
        assert USER_AGENT.startswith("JobConnect/")

    def test_sleeps_between_requests(self, monkeypatch):
        monkeypatch.setattr(mdes_wings.time, "monotonic", lambda: 100.0)
        pauses = []
        client = PoliteClient(delay=2.5, session=FakeSession(), sleep=pauses.append)

        client.request("GET", "https://wings.example.test/a")
        assert pauses == []  # no pause before the first request
        client.request("GET", "https://wings.example.test/b")

        assert pauses == [2.5]
        assert client.used == 2

    def test_no_sleep_when_delay_already_passed(self, monkeypatch):
        monkeypatch.setattr(mdes_wings.time, "monotonic", lambda: 100.0)
        pauses = []
        client = PoliteClient(delay=2.5, session=FakeSession(), sleep=pauses.append)

        client.request("GET", "https://wings.example.test/a")  # finished at 100.0
        monkeypatch.setattr(mdes_wings.time, "monotonic", lambda: 103.0)
        client.request("GET", "https://wings.example.test/b")

        assert pauses == []

    def test_returns_text_and_passes_form_data(self):
        session = FakeSession(lambda m, u, d: FakeResponse(text="<p>page</p>"))
        client = PoliteClient(delay=0, session=session, sleep=lambda s: None)

        assert client.request("POST", "https://wings.example.test/f", {"k": "v"}) == "<p>page</p>"
        assert session.calls == [("POST", "https://wings.example.test/f", {"k": "v"})]

    def test_non_200_stops(self):
        client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: FakeResponse(503)),
                              sleep=lambda s: None)

        with pytest.raises(CollectorStoppedError, match="503"):
            client.request("GET", "https://wings.example.test/a")

    def test_network_error_stops(self):
        client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: TimeoutError()),
                              sleep=lambda s: None)

        with pytest.raises(CollectorStoppedError, match="TimeoutError"):
            client.request("GET", "https://wings.example.test/a")

    def test_maintenance_page_stops(self):
        page = "<html><body><h1>The site is down for maintenance</h1></body></html>"
        client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: FakeResponse(
            text=page)), sleep=lambda s: None)

        with pytest.raises(CollectorStoppedError, match="maintenance"):
            client.request("GET", "https://wings.example.test/a")

    def test_undergoing_maintenance_page_stops(self):
        # The wording the MDES site used on 2026-11-17
        page = ("<html><body><p>The example service is currently undergoing maintenance."
                "</p></body></html>")
        client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: FakeResponse(
            text=page)), sleep=lambda s: None)

        with pytest.raises(CollectorStoppedError, match="maintenance page"):
            client.request("GET", "https://wings.example.test/a")

    def test_budget_stops(self):
        session = FakeSession()
        client = PoliteClient(delay=0, budget=2, session=session, sleep=lambda s: None)
        client.request("GET", "https://wings.example.test/a")
        client.request("GET", "https://wings.example.test/b")

        with pytest.raises(CollectorStoppedError, match="budget"):
            client.request("GET", "https://wings.example.test/c")
        assert len(session.calls) == 2

    def test_detail_requests_use_detail_session(self):
        search, details = FakeSession(), FakeSession()
        client = PoliteClient(delay=0, session=search, detail_session=details,
                              sleep=lambda s: None)

        client.request("GET", "https://wings.example.test/search")
        client.request("GET", "https://wings.example.test/job/1", detail=True)

        assert [u for _, u, _ in search.calls] == ["https://wings.example.test/search"]
        assert [u for _, u, _ in details.calls] == ["https://wings.example.test/job/1"]
        assert details.headers["User-Agent"] == USER_AGENT
        assert client.used == 2  # one budget and one pace for both sessions

    def test_given_session_is_reused_for_details(self):
        session = FakeSession()
        client = PoliteClient(delay=0, session=session, sleep=lambda s: None)

        client.request("GET", "https://wings.example.test/job/1", detail=True)

        assert client.detail_session is session
        assert len(session.calls) == 1

    def test_new_search_clears_cookies(self):
        session = FakeSession()
        PoliteClient(session=session, sleep=lambda s: None).new_search()

        assert session.cookies.cleared == 1


# -- collect -----------------------------------------------------------------------------------


def simple_detail(job_id: str) -> str:
    return detail_page(job_id, f"Synthetic Job {job_id}", company="Example Employer",
                       source="MDES", job_type_html="Full-Time - Permanent",
                       address_html="100 Example Street<br/>Forest, Mississippi 39074")


class FakeWings:
    """
    A fake WINGS site behind a FakeSession. ``letters`` maps a search letter to its
    results pages, each a list of (job ID, posted M/D/YYYY). ``fail_details`` lists job IDs
    whose detail page answers 500.
    """

    def __init__(self, letters, total=15, fail_details=()):
        self.letters = letters
        self.total = total
        self.fail_details = set(fail_details)
        self.letter = None
        self.session = FakeSession(self.handle)
        self.detail_session = None

    def handle(self, method, url, data):
        if method == "GET" and url == BASE_URL + LOOKUP_PATH + "?orderBy=openDate&orderDir=desc":
            return FakeResponse(text=form_page())
        if method == "POST":
            assert url == BASE_URL + SESSION_PATH + "?execution=e1s1&_eventId=search"
            assert data["maxDistance"] == "350" and data["searchType"] == "TITLE"
            self.letter = data["keyword"]
            return FakeResponse(text=self.results(1))
        if "_eventId=page&page=" in url:
            assert url.startswith(BASE_URL + SESSION_PATH)
            return FakeResponse(text=self.results(int(url.rsplit("=", 1)[1])))
        if url.startswith(BASE_URL + "/wings/job/"):
            job_id = url.rsplit("/", 1)[1]
            assert url == JOB_URL.format(job_id=job_id)
            if job_id in self.fail_details:
                return FakeResponse(500, "error")
            return FakeResponse(text=simple_detail(job_id))
        raise AssertionError(f"unexpected request {method} {url}")

    def results(self, number):
        pages = self.letters.get(self.letter, [])
        rows = pages[number - 1] if number <= len(pages) else []
        items = [result_item(job_id, f"Synthetic Job {job_id}", "Example Employer",
                             "Forest", "MS", posted) for job_id, posted in rows]
        return results_page(items, total=self.total, letter=self.letter, pages=len(pages))

    def client(self, budget=100, separate_details=False):
        if separate_details:
            self.detail_session = FakeSession(self.handle)
        return PoliteClient(delay=0, budget=budget, session=self.session,
                            detail_session=self.detail_session, sleep=lambda s: None)

    def all_calls(self):
        return self.session.calls + (self.detail_session.calls if self.detail_session else [])

    def detail_requests(self):
        return [url.rsplit("/", 1)[1] for _, url, _ in self.all_calls()
                if url.startswith(BASE_URL + "/wings/job/")]


TWO_PAGES = {
    "a": [
        [("900001", "11/17/2026"), ("900002", "11/16/2026"), ("NLX900000001", "11/15/2026")],
        [("900003", "11/10/2026"), ("900004", "11/09/2026"), ("900005", "11/14/2026")],
    ],
}


class TestCollect:
    def test_stops_at_cutoff_date(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        # window of 7 days: cutoff 11/10 is kept, 11/09 and everything after it is not
        report = collect(site.client(), store, window_days=7, letters=("a",), today=TODAY)

        assert site.detail_requests() == ["900001", "900002", "NLX900000001", "900003"]
        assert sorted(store.records) == ["900001", "900002", "900003", "NLX900000001"]
        assert (report.listed, report.new, report.already_had) == (4, 4, 0)
        assert report.stopped is None
        # form, search (page 1), page 2, then four detail pages
        assert report.requests == len(site.session.calls) == 3 + 4

    def test_job_pages_use_detail_session(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        report = collect(site.client(separate_details=True), store, window_days=7,
                         letters=("a",), today=TODAY)

        job_prefix = BASE_URL + "/wings/job/"
        assert not [u for _, u, _ in site.session.calls if u.startswith(job_prefix)]
        assert len(site.session.calls) == 3  # form, search, page 2
        assert [u.rsplit("/", 1)[1] for _, u, _ in site.detail_session.calls] == [
            "900001", "900002", "NLX900000001", "900003"]
        assert report.new == 4 and report.stopped is None
        assert report.requests == 7

    def test_empty_later_page_stops_run(self, tmp_path):
        letters = {"a": [[("900001", "11/17/2026"), ("900002", "11/16/2026")], []]}
        site = FakeWings(letters, total=15)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        report = collect(site.client(), store, window_days=7, letters=("a", "e"),
                         today=TODAY)

        assert report.stopped == ("results page 2 for 'a' came back empty "
                                  "(the search session ended)")
        assert sorted(store.records) == ["900001", "900002"]  # kept
        assert not [d for m, _, d in site.session.calls if m == "POST" and
                    d["keyword"] == "e"]  # the run stopped before the next letter

    def test_empty_first_page_is_not_an_error(self, tmp_path):
        site = FakeWings({"a": [[]], "e": [[("900001", "11/17/2026")]]}, total=0)

        report = collect(site.client(), CollectionStore(tmp_path / "e.jsonl"),
                         window_days=7, letters=("a", "e"), today=TODAY)

        assert report.stopped is None
        assert report.new == 1

    def test_new_search_per_letter(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        collect(site.client(), CollectionStore(tmp_path / "s.jsonl"), window_days=7,
                letters=("a", "e"), today=TODAY)

        assert site.session.cookies.cleared == 2
        posts = [d["keyword"] for m, _, d in site.session.calls if m == "POST"]
        assert posts == ["a", "e"]

    def test_stored_record_shape(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        store = CollectionStore(tmp_path / "mdes.jsonl")
        collect(site.client(), store, window_days=7, letters=("a",), today=TODAY)

        lines = (tmp_path / "mdes.jsonl").read_text(encoding="utf-8").splitlines()
        first = json.loads(lines[0])
        assert first["job_id"] == "900001"
        assert first["listed"]["posted"] == "2026-11-17"
        assert first["listed"]["city"] == "Forest"
        assert first["detail"]["title"] == "Synthetic Job 900001"
        assert first["detail"]["company"] == "Example Employer"
        assert "collected_at" in first

    def test_skips_jobs_already_stored(self, tmp_path):
        store = CollectionStore(tmp_path / "mdes.jsonl")
        store.add(stored(job_id="900002"))
        site = FakeWings(TWO_PAGES)

        report = collect(site.client(), store, window_days=7, letters=("a",), today=TODAY)

        assert "900002" not in site.detail_requests()
        assert report.already_had == 1
        assert report.new == 3
        assert store.records["900002"]["listed"]["title"] == "Listed Title"  # not replaced

    def test_dedupes_across_letters(self, tmp_path):
        letters = {
            "a": [[("900001", "11/17/2026"), ("900002", "11/16/2026")]],
            "e": [[("900002", "11/16/2026"), ("900006", "11/15/2026")]],
        }
        site = FakeWings(letters, total=2)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        report = collect(site.client(), store, window_days=7, letters=("a", "e"), today=TODAY)

        assert site.detail_requests() == ["900001", "900002", "900006"]
        assert (report.listed, report.new) == (3, 3)
        assert len(store) == 3

    def test_stops_at_max_jobs(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        report = collect(site.client(), store, window_days=7, max_jobs=2, letters=("a",),
                         today=TODAY)

        assert len(store) == 2
        assert site.detail_requests() == ["900001", "900002"]
        assert report.stopped is not None and "2 new jobs" in report.stopped

    def test_max_jobs_counts_only_new_jobs(self, tmp_path):
        # A full file must not stop daily top-ups: the cap is per run
        store = CollectionStore(tmp_path / "mdes.jsonl")
        store.add(stored(job_id="800001"))
        site = FakeWings(TWO_PAGES)

        report = collect(site.client(), store, window_days=7, max_jobs=2, letters=("a",),
                         today=TODAY)

        assert site.detail_requests() == ["900001", "900002"]
        assert report.new == 2 and report.stopped

    def test_budget_stop_is_reported(self, tmp_path):
        site = FakeWings(TWO_PAGES)
        store = CollectionStore(tmp_path / "mdes.jsonl")

        report = collect(site.client(budget=4), store, window_days=7, letters=("a",),
                         today=TODAY)

        assert len(store) == 2  # form + results page + 2 details
        assert "budget" in report.stopped
        assert report.requests == 4

    def test_missing_search_form_stops(self, tmp_path):
        session = FakeSession(lambda m, u, d: FakeResponse(text="<html><body></body></html>"))
        client = PoliteClient(delay=0, session=session, sleep=lambda s: None)

        report = collect(client, CollectionStore(tmp_path / "x.jsonl"), today=TODAY)

        assert "search form" in report.stopped
        assert len(session.calls) == 1

    def test_error_keeps_stored_jobs_and_resumes(self, tmp_path):
        path = tmp_path / "mdes.jsonl"
        failing = FakeWings(TWO_PAGES, fail_details={"NLX900000001"})

        first = collect(failing.client(), CollectionStore(path), window_days=7,
                        letters=("a",), today=TODAY)

        assert "500" in first.stopped
        assert first.new == 2
        assert sorted(CollectionStore(path).records) == ["900001", "900002"]

        site = FakeWings(TWO_PAGES)
        second = collect(site.client(), CollectionStore(path), window_days=7,
                         letters=("a",), today=TODAY)

        assert site.detail_requests() == ["NLX900000001", "900003"]
        assert (second.already_had, second.new) == (2, 2)
        assert second.stopped is None
        store = CollectionStore(path)
        assert sorted(store.records) == ["900001", "900002", "900003", "NLX900000001"]
        assert len(path.read_text(encoding="utf-8").splitlines()) == 4

    def test_progress_callback(self, tmp_path):
        rows = [(f"9{n:05d}", "11/17/2026") for n in range(1, 26)]
        site = FakeWings({"a": [rows]}, total=25)
        seen = []

        collect(site.client(), CollectionStore(tmp_path / "p.jsonl"), window_days=7,
                letters=("a",), today=TODAY, on_progress=lambda r: seen.append(r.new))

        assert seen == [25]


# -- CollectionStore and MdesWingsSource -----------------------------------------------------


class TestCollectionStore:
    def test_round_trip(self, tmp_path):
        path = tmp_path / "nested" / "mdes.jsonl"
        store = CollectionStore(path)
        store.add(stored(job_id="900001"))
        store.add(stored(job_id="900002"))

        reloaded = CollectionStore(path)
        assert len(reloaded) == 2
        assert "900001" in reloaded and "900009" not in reloaded

    def test_later_line_wins(self, tmp_path):
        path = tmp_path / "mdes.jsonl"
        store = CollectionStore(path)
        store.add(stored(job_id="900001", listed={"title": "Old"}))
        store.add(stored(job_id="900001", listed={"title": "New"}))

        reloaded = CollectionStore(path)
        assert len(reloaded) == 1
        assert reloaded.records["900001"]["listed"]["title"] == "New"


def write_store(path, *records):
    store = CollectionStore(path)
    for record in records:
        store.add(record)
    return path


@pytest.fixture
def mdes_file(tmp_path):
    return write_store(
        tmp_path / "mdes.jsonl",
        stored(job_id="900001", listed={"city": "Forest", "state": "MS"},
               detail={"title": "RN Night Shift", "company": "Example Health Center",
                       "description": "Night shift RN.", "job_type": "Full-Time - Permanent",
                       "occupation": "Registered Nurses"}),
        stored(job_id="NLX900000001", listed={"city": "Jackson", "state": "MS",
                                               "title": "Data Analyst"},
               detail={"description": "Analyze program data."}),
        stored(job_id="SPB9000001", listed={"city": "us", "state": "MS",
                                             "title": "Charge Nurse Supervisor"},
               detail={"address": ["us"], "latitude": 32.36, "longitude": -89.47}),
    )


@pytest.fixture
def stub_lookups(monkeypatch):
    """A stub O*NET lookup and a small place table, so data/ files are not needed."""
    monkeypatch.setattr(mdes_wings, "_occupation_code",
                        lambda title: "29-1141.00" if title == "Registered Nurses" else None)
    monkeypatch.setattr(places_module, "default_places", lambda: SMALL_PLACES)


@pytest.fixture
def repo(tmp_path) -> JobRepository:
    return JobRepository.from_url(f"sqlite:///{tmp_path / 'jobs.db'}")


@pytest.mark.usefixtures("stub_lookups")
class TestMdesWingsSource:
    def test_reads_store(self, mdes_file):
        page = MdesWingsSource(mdes_file).fetch_page()

        assert [r["source_job_id"] for r in page.records] == [
            "900001", "NLX900000001", "SPB9000001"]
        assert page.next_cursor is None
        by_id = {r["source_job_id"]: r for r in page.records}
        assert by_id["900001"]["soc_code"] == "29-1141.00"
        assert by_id["SPB9000001"]["location"] == "Forest, MS"  # from the map point

    def test_pages(self, mdes_file):
        source = MdesWingsSource(mdes_file, page_size=2)
        pages = list(source.iter_pages())

        assert [len(p.records) for p in pages] == [2, 1]

    def test_missing_file(self, tmp_path):
        with pytest.raises(SourceFetchError, match="collect_mdes.py"):
            MdesWingsSource(tmp_path / "none.jsonl").fetch_page()

    def test_not_a_full_snapshot(self, tmp_path):
        source = MdesWingsSource(tmp_path / "none.jsonl")

        assert source.full_snapshot is False
        assert source.name == "mdes"

    def test_ingest_loads_real_jobs(self, mdes_file, repo):
        report = ingest(MdesWingsSource(mdes_file), repo, now=NOW)

        assert report.succeeded, report.error
        assert report.full_snapshot is False
        assert (report.fetched, report.created, report.failed) == (3, 3, 0)
        assert repo.count("mdes") == 3
        assert repo.count("mdes", ACTIVE) == 3
        posting = repo.get("mdes:900001")
        assert posting.is_synthetic is False
        assert posting.title == "RN Night Shift"
        assert posting.location == "Forest, MS"
        assert posting.apply_url == "https://wings.mdes.ms.gov/wings/job/900001"

    def test_missing_file_fails_ingest_without_changes(self, tmp_path, repo):
        report = ingest(MdesWingsSource(tmp_path / "none.jsonl"), repo, now=NOW)

        assert not report.succeeded
        assert "collect_mdes.py" in report.error
        assert repo.count("mdes") == 0


@pytest.mark.usefixtures("stub_lookups")
def test_retire_fixture_source(mdes_file, repo):
    fixture_report = ingest(FixtureJobSource(), repo, now=NOW)
    assert fixture_report.succeeded, fixture_report.error
    active_fixtures = repo.count("fixture", ACTIVE)
    assert active_fixtures > 0
    assert ingest(MdesWingsSource(mdes_file), repo, now=NOW).succeeded

    retired = repo.retire_source("fixture")

    assert retired == active_fixtures
    assert repo.count("fixture", ACTIVE) == 0
    assert repo.count("fixture", INACTIVE) == repo.count("fixture")
    assert repo.count("mdes", ACTIVE) == 3
    assert repo.retire_source("fixture") == 0


class TestPrune:
    def test_old_jobs_are_dropped_from_the_file(self, tmp_path):
        path = tmp_path / "mdes.jsonl"
        store = CollectionStore(path)
        store.add(stored(job_id="800001", listed={"posted": "2026-09-01"}))
        store.add(stored(job_id="800002", listed={"posted": "2026-11-10"}))

        assert store.prune(date(2026, 10, 3)) == 1
        assert list(CollectionStore(path).records) == ["800002"]
        assert store.prune(date(2026, 10, 3)) == 0

    def test_collect_prunes_before_collecting(self, tmp_path):
        store = CollectionStore(tmp_path / "mdes.jsonl")
        store.add(stored(job_id="800001", listed={"posted": "2026-09-01"}))
        site = FakeWings(TWO_PAGES)

        report = collect(site.client(), store, window_days=7, letters=("a",), today=TODAY)

        assert report.pruned == 1
        assert "800001" not in store


class SteppingWings(FakeWings):
    """Each results page has a new step number; only the latest step is remembered."""

    def __init__(self, letters, **kwargs):
        super().__init__(letters, **kwargs)
        self.step = 2

    def handle(self, method, url, data):
        if "_eventId=page&page=" in url:
            assert f"execution=e1s{self.step}&" in url, "a forgotten step was used"
            self.step += 1
        return super().handle(method, url, data)

    def results(self, number):
        pages = self.letters.get(self.letter, [])
        rows = pages[number - 1] if number <= len(pages) else []
        items = [result_item(job_id, f"Synthetic Job {job_id}", "Example Employer",
                             "Forest", "MS", posted) for job_id, posted in rows]
        return results_page(items, total=self.total, letter=self.letter, pages=len(pages),
                            step=self.step)


def test_paging_follows_each_pages_new_step(tmp_path):
    pages = {"a": [[(f"9{p}000{n}", "11/17/2026") for n in range(3)] for p in range(4)]}
    site = SteppingWings(pages, total=40)  # 4 pages of 10 as far as paging knows
    store = CollectionStore(tmp_path / "mdes.jsonl")

    report = collect(site.client(), store, window_days=7, letters=("a",), today=TODAY)

    assert report.stopped is None
    assert (report.listed, report.new) == (12, 12)


def test_busy_answer_is_retried_once_after_a_wait():
    answers = iter([FakeResponse(503, "busy"), FakeResponse(text="<html>ok</html>")])
    waits = []
    client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: next(answers)),
                          sleep=waits.append)

    assert client.request("GET", "https://example.org/x") == "<html>ok</html>"
    assert mdes_wings.BUSY_WAIT_SECONDS in waits
    assert client.used == 2


def test_still_busy_after_the_wait_stops_the_run():
    client = PoliteClient(delay=0, session=FakeSession(lambda m, u, d: FakeResponse(503, "x")),
                          sleep=lambda s: None)

    with pytest.raises(CollectorStoppedError, match="503"):
        client.request("GET", "https://example.org/x")
    assert client.used == 2
