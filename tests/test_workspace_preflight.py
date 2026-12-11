"""Synthetic metadata graphs and CLI boundaries; no application configuration."""
from copy import deepcopy
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.services.workspace_preflight import Assessment, PreflightIncomplete, reference_payload
from scripts.workspace_preflight import main, source_dsn, write_private_report


def graph():
    data=Assessment();agency,user=str(uuid4()),str(uuid4())
    data.agencies.add(agency)
    data.users[user]={'role':'analyst','agency':agency}
    return data,agency,user


def test_two_accounts_of_the_same_company_retain_distinct_candidate_owners():
    data,agency,user=graph();other,company=str(uuid4()),str(uuid4())
    data.agencies.add(company);data.users[other]={'role':'viewer','agency':agency}
    for owner in [user,other]:
        node=data.node('model',uuid4());data.owner(node,owner,direct=True)
    summary,private=data.report({'workspaces':False})
    assert summary['counts']['model']['resolved']==2
    assert len({r['candidate_owner'] for r in private['resources']})==2
    assert not summary['automatic_assignment'] and not summary['migration_ready']
    assert all(owner not in json.dumps(summary) for owner in [user,other,agency])


@pytest.mark.parametrize('case,state,reason',[
    ('unknown','invalid','owner_not_present'),('supervisor','invalid','owner_not_ordinary'),
    ('bad_uuid','invalid','invalid_owner_identifier'),('missing','missing','owner_missing'),
    ('company_missing','missing','agency_missing'),('wrong_company','invalid','agency_not_present'),
])
def test_identity_evidence_is_validated(case,state,reason):
    data,agency,user=graph();node=data.node('model',uuid4())
    if case=='supervisor':data.users[user]['role']='supervisor'
    if case=='company_missing':data.users[user]['agency']=None
    if case=='wrong_company':data.agencies.clear()
    if case!='missing':data.owner(node,'bad' if case=='bad_uuid' else str(uuid4()) if case=='unknown' else user,direct=True)
    row=data.report({})[1]['resources'][0]
    assert row['classification']==state and reason in row['reasons']


def test_foreign_parent_and_historical_agency_are_reported_without_reassignment():
    data,agency,user=graph();other=str(uuid4());old=str(uuid4())
    data.users[other]={'role':'analyst','agency':agency};data.agencies.add(old)
    model=data.node('model',uuid4());data.owner(model,other,direct=True)
    bus=data.node('bus',uuid4());data.owner(bus,user,direct=True);data.link(bus,'model',model.id)
    data.agency(bus,old)
    before=deepcopy(data.users)
    report=data.report({})[1]['resources']
    row=next(r for r in report if r['kind']=='bus')
    assert row['classification']=='conflicting'
    assert {'owner_conflict','agency_conflict'}<=set(row['reasons'])
    assert data.users==before
    assert next(r for r in report if r['kind']=='model')['classification']=='resolved'


def test_cycles_terminate_and_derived_attribution_never_claims_authorization():
    data,agency,user=graph()
    a,b=data.node('shift',uuid4()),data.node('auxiliary_trip',uuid4())
    data.owner(a,user);data.link(a,b.kind,b.id);data.link(b,a.kind,a.id)
    summary,private=data.report({})
    assert all(r['classification']=='resolved' for r in private['resources'])
    assert all('derived_owner_requires_policy' in r['reasons'] for r in private['resources'])
    assert not summary['migration_ready']


@pytest.mark.parametrize('value',[{},'not-an-array',[None],['not-a-uuid']])
def test_malformed_embedded_references_are_not_silently_ignored(value):
    data,_,user=graph();node=data.node('optimization',uuid4());data.owner(node,user,direct=True)
    data.references(node,'shift',value)
    assert data.report({})[1]['resources'][0]['classification']=='invalid'


def test_dangling_and_invalid_dependencies_propagate_to_all_dependants():
    data,_,user=graph();a,b=data.node('model',uuid4()),data.node('bus',uuid4())
    data.owner(a,user,direct=True);data.link(a,'model',uuid4());data.link(b,'model',a.id)
    assert all(r['classification']=='invalid' for r in data.report({})[1]['resources'])


def test_identical_metadata_has_deterministic_order_and_private_digest():
    data,_,user=graph()
    for _ in range(4):data.owner(data.node('model',uuid4()),user,direct=True)
    other=deepcopy(data);other.resources=dict(reversed(list(other.resources.items())))
    assert data.report({})==other.report({})


def test_explicit_limits_stop_incomplete_assessments():
    data=Assessment(max_resources=1,max_links=1)
    a=data.node('model',uuid4())
    with pytest.raises(PreflightIncomplete):data.node('model',uuid4())
    data.link(a,'model',uuid4())
    with pytest.raises(PreflightIncomplete):data.link(a,'model',uuid4())
    with pytest.raises(PreflightIncomplete):reference_payload({'refs':'x'*65_537})


@pytest.mark.parametrize('value',[None,'sqlite://private-canary','postgresql://u:private-canary@host/db?options=secret','postgresql://host/db#private-canary'])
def test_source_requires_an_explicit_unambiguous_environment_dsn(monkeypatch,value):
    monkeypatch.setenv('DATABASE_URL','postgresql://private-api-canary@host/db')
    if value is None:monkeypatch.delenv('WORKSPACE_PREFLIGHT_DATABASE_URL',raising=False)
    else:monkeypatch.setenv('WORKSPACE_PREFLIGHT_DATABASE_URL',value)
    with pytest.raises(PreflightIncomplete):source_dsn()


def test_cli_failure_is_redacted_and_has_no_private_or_api_dsn_fallback(monkeypatch,capsys):
    monkeypatch.delenv('WORKSPACE_PREFLIGHT_DATABASE_URL',raising=False)
    monkeypatch.setenv('DATABASE_URL','postgresql://private-api-canary@host/db')
    assert main([])==1
    result=capsys.readouterr()
    assert result.out=='' and json.loads(result.err)['complete'] is False
    assert 'private' not in result.err


def test_private_report_is_exclusive_non_symlink_mode_0600_outside_git(tmp_path):
    report=tmp_path/'operator.json';write_private_report(report,{'private':'synthetic'})
    assert report.stat().st_mode&0o777==0o600
    with pytest.raises(FileExistsError):write_private_report(report,{})
    link=tmp_path/'link';link.symlink_to(report)
    with pytest.raises(FileExistsError):write_private_report(link,{})
    (tmp_path/'.git').mkdir()
    with pytest.raises(PreflightIncomplete):write_private_report(tmp_path/'in-repo.json',{})
    assert json.loads(report.read_text())=={'private':'synthetic'}


@pytest.mark.parametrize('args',[['--max-rows','0'],['--statement-seconds','31'],['--timeout-seconds','301']])
def test_cli_bounds_are_explicit(args):
    with pytest.raises(SystemExit) as error:main(args)
    assert error.value.code==2
