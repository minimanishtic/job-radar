from datetime import datetime, timedelta, timezone

from radar import filters
from radar.models import Job
from radar.score import score


def J(title="Head of Business Operations", location="", desc="", remote=None, salary="", company="Acme", **kw):
    return Job(source="Test", title=title, company=company, url="https://x.test/1", location=location,
               description=desc, remote=remote, salary=salary, **kw)


# ---- role family
def test_target_titles_pass():
    for t in ["Business Head - Test Prep", "Category Head, Grocery", "General Manager", "Country Manager India",
              "Head of Strategy & Operations", "Chief of Staff to CEO", "Founder's Office - Lead",
              "Director, Business Operations", "AVP - Business", "Head of Growth", "AI Transformation Lead"]:
        assert filters.role_family(J(title=t)), t


def test_junk_titles_blocked():
    for t in ["Senior Software Engineer", "Business Operations Analyst", "Associate, Strategy", "Store General Manager",
              "Restaurant General Manager", "Executive Assistant to CEO", "Data Scientist", "Talent Acquisition Head",
              "Strategy Intern", "Account Executive"]:
        assert not filters.role_family(J(title=t)), t


def test_associate_director_allowed():
    assert filters.role_family(J(title="Associate Director - Business"))


# ---- location / JD harness
def test_india_always_ok():
    tag, _ = filters.location_tag(J(location="Bengaluru, Karnataka"))
    assert tag == "India"


def test_no_sponsorship_abroad_blocked():
    for d in ["We are unable to sponsor visas for this role.",
              "This position does not offer visa sponsorship.",
              "Candidates must be authorized to work in the United States without sponsorship.",
              "You must have the right to work in the UK.",
              "Applicants must currently reside in Germany.",
              "US citizens only due to security clearance requirements.",
              "Must be based in the San Francisco Bay Area."]:
        tag, why = filters.location_tag(J(location="New York, NY", desc=d))
        assert tag is None, d


def test_remote_fenced_blocked():
    tag, _ = filters.location_tag(J(location="Remote - US", remote=True, desc="Great team."))
    assert tag is None
    tag, _ = filters.location_tag(J(location="Remote (EMEA only)", remote=True))
    assert tag is None


def test_remote_global_ok():
    tag, _ = filters.location_tag(J(location="Remote", remote=True, desc="We hire anywhere in the world."))
    assert tag == "Remote"
    tag, _ = filters.location_tag(J(location="Remote - APAC", remote=True))
    assert tag == "Remote"


def test_remote_must_be_in_india_ok():
    tag, _ = filters.location_tag(J(location="Remote", remote=True, desc="Must be based in India."))
    assert tag == "Remote"


def test_visa_positive():
    tag, _ = filters.location_tag(J(location="Dubai, UAE", desc="We offer visa sponsorship and a relocation package."))
    assert tag == "Visa/Relocation"
    tag, _ = filters.location_tag(J(location="Singapore", desc="Relocation assistance provided."))
    assert tag == "Visa/Relocation"


def test_abroad_silent_is_unclear():
    tag, _ = filters.location_tag(J(location="London, UK", desc="Lead our ops team."))
    assert tag == "Abroad-unclear"


def test_portal_visa_flag():
    tag, _ = filters.location_tag(J(location="Berlin", company_meta={"visa_sponsorship": True}))
    assert tag == "Visa/Relocation"


# ---- comp
def test_comp_band():
    assert filters.comp_band("₹40-55 LPA") == "ok"
    assert filters.comp_band("12-18 Lacs P.A.") == "low"
    assert filters.comp_band("$150,000 - $180,000") == "ok"
    assert filters.comp_band("Not disclosed") == "unknown"


# ---- score ordering
def test_score_prefers_fresh_india_business_head():
    now = datetime.now(timezone.utc)
    a = J(title="Business Head", location="Gurgaon", posted_at=now - timedelta(hours=5), salary="45-60 LPA")
    a.loc_tag = "India"
    b = J(title="Business Operations Manager", location="London", posted_at=now - timedelta(days=6))
    b.loc_tag = "Abroad-unclear"
    assert score(a, 30, now) > score(b, 12, now) + 30


def test_functional_heads_blocked():
    for t in ["General Manager - Corporate Affairs & Policy Advocacy", "Deputy General Manager - Industrial Relations",
              "Head of Finance", "GM - HR", "Plant Head", "Head - Procurement", "Head of Product Design"]:
        assert not filters.role_family(J(title=t)), t


def test_sales_heads_ranked_below_business_heads():
    now = datetime.now(timezone.utc)
    a = J(title="Business Head", location="Pune", posted_at=now); a.loc_tag = "India"
    b = J(title="Head of Sales & Business Development", location="Pune", posted_at=now); b.loc_tag = "India"
    assert score(a, 30, now) > score(b, 30, now)


def test_india_portal_defaults_to_india_and_blocks_overseas_spam():
    j = J(title="Business Head", location="Vadodara"); j.source = "Naukri"
    assert filters.location_tag(j)[0] == "India"
    j = J(title="General Manager", location="Australia, Canada, Germany"); j.source = "Naukri"
    assert filters.location_tag(j)[0] is None
    assert filters.location_tag(J(location="Cuttack, Odisha"))[0] == "India"


def test_more_junk_titles_blocked():
    for t in ["Deputy General Manager Human Resource", "Machining - General Manager", "Walk-in || General Manager"]:
        assert not filters.role_family(J(title=t)), t


def test_country_remote_is_not_global_remote():
    assert filters.location_tag(J(location="San Francisco, CA", remote=True, desc="Lead ops."))[0] == "Abroad-unclear"
    assert filters.location_tag(J(location="Denmark", remote=True))[0] == "Abroad-unclear"
    assert filters.location_tag(J(location="Remote", remote=True))[0] == "Remote"
    assert filters.location_tag(J(location="Remote - Worldwide", remote=True))[0] == "Remote"


def test_hotel_and_technical_ops_blocked():
    for t in ["General Manager - Park Inn By Radisson", "Cluster General Manager - Hilton", "Head Information Technology Operations",
              "Head of Data Operations", "Head of Revenue Operations (RevOps)", "Global Head of Customer Success Operations",
              "Head of Software Operations"]:
        assert not filters.role_family(J(title=t)), t


def test_perk_wfa_is_not_visa_signal():
    tag, _ = filters.location_tag(J(location="Copenhagen", desc="Enjoy 4 weeks of work from anywhere per year."))
    assert tag == "Abroad-unclear"


def test_global_word_in_jd_does_not_make_country_role_remote():
    assert filters.location_tag(J(location="Denmark", remote=True, desc="Join our global team."))[0] == "Abroad-unclear"


def test_overseas_on_india_portal_blocked():
    j = J(title="General Manager - Mining Operations", location="Nigeria, Overseas"); j.source = "IIMJobs"
    assert filters.location_tag(j)[0] is None
