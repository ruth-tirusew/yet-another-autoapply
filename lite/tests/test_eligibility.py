from jobcrawl.filters import is_job_eligible
from jobcrawl.keywords import is_relevant

ET = {"basics": {"location": {"countryCode": "ET"}}}
US = {"basics": {"location": {"countryCode": "US"}}}


def job(description="", location="Worldwide", title="Software Engineer"):
    return {"title": title, "location": location, "description_full": description}


def test_hard_us_statements_exclude_a_non_us_candidate_even_when_tagged_worldwide():
    for text in (
        "Applicant must be a U.S. citizen, lawful permanent resident, or protected individual (ITAR).",
        "You must be a U.S. Person.",
        "DHS EOD requires U.S. Citizenship.",
        "Must be eligible to obtain and maintain a U.S. Secret security clearance.",
        "This role is remote and based in the U.S.",
        "Authorization to work in the USA",
        "Fully remote in the United States or listed European countries.",
    ):
        assert not is_job_eligible(job(text), ET)[0], text


def test_us_candidate_is_unaffected():
    assert is_job_eligible(job("You must be a U.S. Person. ITAR applies."), US)[0]


def test_based_in_and_residence_bullets_restrict():
    assert not is_job_eligible(job("Requirements\n•   Based in Malaysia available remotely."), ET)[0]
    assert not is_job_eligible(job("Requirements\n• Residence in Poland, with a valid work authorization."), ET)[0]


def test_company_blurbs_and_form_questions_do_not_restrict():
    for text in (
        "We are based in Berlin and hire everywhere.",
        "If you are not based in the US, UK or Kenya, we will share a salary benchmark.",
        "If you are based in the U.S. please provide your zipcode.",
    ):
        assert is_job_eligible(job(text), ET)[0], text


def test_country_in_title_restricts():
    assert not is_job_eligible(job(title="AI Engineer (France)", location="Remote"), ET)[0]
    assert not is_job_eligible(job(title="Platform Engineer - US Remote"), ET)[0]
    assert is_job_eligible(job(title="Backend Engineer (Remote)"), ET)[0]


def test_plain_worldwide_job_is_eligible():
    assert is_job_eligible(job("Build APIs with Python and Postgres."), ET)[0]


def test_keyword_relevance_uses_primary_groups_and_excludes():
    assert is_relevant("Senior Backend Engineer")
    assert is_relevant("Python Developer")
    assert not is_relevant("Marketing Manager")
    assert not is_relevant("Backend Engineer (volunteer)")


def test_ashby_hybrid_role_keeps_its_place_even_when_flagged_remote():
    from jobcrawl.adapters.ashby import _location

    hybrid = {"location": "Toronto", "isRemote": True, "workplaceType": "Hybrid",
              "address": {"postalAddress": {"addressCountry": "Canada"}}}
    assert _location(hybrid)[0] == "Toronto, Canada"
    assert _location({**hybrid, "workplaceType": "Remote"})[0] == "Remote - Toronto, Canada"
    assert _location({"location": "", "isRemote": True, "workplaceType": "Remote"})[0] == "Remote"
