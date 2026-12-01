"""Regressions for the server audit of December 2026 (portal-code findings 4, 7-9, 12-17)."""
import io
import json

import pytest
from pypdf import PdfWriter
from pypdf.generic import ArrayObject,DictionaryObject,NameObject,TextStringObject

from operations.configuration import ConfigurationError,PREVIOUS_POLICY,SECURITY_POLICY,adopt_security_policy,configure,render_nginx,validate_trusted_proxies
from portal import models as m
from portal.file_processing import ProcessingError,pdf_reader
from .conftest import API,TEST_PASSWORD
from .test_imports import make_file
from .test_production_operations import ROOT,installation_root  # noqa: F401  (pytest fixture)


# 4. real client address behind the host proxy
def test_nginx_without_trusted_proxy_keeps_the_tcp_peer():
    rendered=render_nginx(ROOT,'portal.test.internal',['10.8.0.0/24'],[],'x'*48)
    assert 'set_real_ip_from' not in rendered and 'real_ip_header' not in rendered and '@@' not in rendered


def test_nginx_trusts_only_the_configured_proxy_for_the_client_address():
    rendered=render_nginx(ROOT,'portal.test.internal',['10.8.0.0/24'],['172.18.0.0/16'],'x'*48)
    assert 'set_real_ip_from 172.18.0.0/16;' in rendered and 'real_ip_header X-Forwarded-For;' in rendered and 'real_ip_recursive on;' in rendered
    server=rendered[rendered.index('server {'):]
    # realip runs before the ACL and the limits, so both see the real client
    assert server.index('real_ip_header')<server.index('allow 10.8.0.0/24;')
    assert rendered.count('proxy_set_header X-Forwarded-For $remote_addr;')==3


@pytest.mark.parametrize('value',['0.0.0.0/0','8.8.8.0/24','172.18.0.1/16','not-a-network','::1/128'])
def test_only_exact_private_proxy_networks_are_trusted(value):
    with pytest.raises(ConfigurationError):validate_trusted_proxies([value])


def test_configure_stores_and_renders_the_trusted_proxy(installation_root):  # noqa: F811
    root,cert,key=installation_root
    configure(root,'https://portal.test.internal','127.0.0.1',['10.8.0.0/24'],cert,key,trusted_proxies=['172.18.0.0/16'])
    assert json.loads((root/'.deploy/installation.json').read_text())['trustedProxies']==['172.18.0.0/16']
    assert 'set_real_ip_from 172.18.0.0/16;' in (root/'.deploy/nginx.conf').read_text()


def test_update_keeps_the_allow_list_it_edited_by_hand(installation_root):  # noqa: F811
    from operations.control import Controller
    root,cert,key=installation_root
    configure(root,'https://portal.test.internal','127.0.0.1',['10.8.0.0/24'],cert,key)
    path=root/'.deploy/nginx.conf';running=path.read_text().replace('    allow 10.8.0.0/24;','    allow 10.8.0.0/24;\n    allow 172.18.0.0/16;')
    path.write_text(running)
    controller=Controller(root)
    networks=controller.adopt_running_networks()
    assert '172.18.0.0/16' in networks['allowNetworks'] and '10.8.0.0/24' in networks['allowNetworks']
    assert json.loads((root/'.deploy/installation.json').read_text())['allowNetworks']==networks['allowNetworks']
    assert (root/'.deploy/nginx.conf.previous').read_text()==running
    controller.render_proxy_config()
    assert 'allow 172.18.0.0/16;' in path.read_text() and 'error_log /dev/stderr error;' in path.read_text()


# 17. nginx errors are logged
def test_nginx_errors_reach_the_container_log():
    template=(ROOT/'deploy/nginx.conf.in').read_text()
    assert '/dev/null' not in template and 'error_log /dev/stderr error;' in template


# 7 and 12. owner decision (ADR 005): issued passwords are changed, one idle hour ends a session
def test_new_installations_use_the_adr_005_policy(installation_root):  # noqa: F811
    from operations.configuration import read_environment
    root,cert,key=installation_root
    configure(root,'https://portal.test.internal','127.0.0.1',['10.8.0.0/24'],cert,key)
    values=read_environment(root/'.deploy/portal.env')
    assert values['REQUIRE_PASSWORD_CHANGE']=='true' and values['SESSION_IDLE_SECONDS']=='3600' and values['SESSION_TTL_SECONDS']=='43200'
    assert values['REQUIRE_MFA']=='none'


def test_update_moves_only_the_old_defaults_forward():
    old={'REQUIRE_PASSWORD_CHANGE':'false','SESSION_IDLE_SECONDS':'43200','SESSION_TTL_SECONDS':'43200'}
    assert adopt_security_policy(old)=={'REQUIRE_PASSWORD_CHANGE':'true','SESSION_IDLE_SECONDS':'3600'}
    assert old['REQUIRE_PASSWORD_CHANGE']=='true' and old['SESSION_IDLE_SECONDS']=='3600'
    custom={'REQUIRE_PASSWORD_CHANGE':'true','SESSION_IDLE_SECONDS':'1800'}
    assert adopt_security_policy(custom)=={} and custom['SESSION_IDLE_SECONDS']=='1800'
    assert set(PREVIOUS_POLICY)<=set(SECURITY_POLICY)


@pytest.mark.django_db
def test_issued_password_must_be_changed_without_mfa(factory,settings):
    settings.REQUIRE_MFA='none';settings.REQUIRE_PASSWORD_CHANGE=True
    _,_,api=factory(ready=False)
    assert api.get('/api/v1/me').json()['mustChangePassword']
    response=api.get('/api/v1/employees')
    assert response.status_code==403 and response.json()['code']=='PASSWORD_CHANGE_REQUIRED'
    changed=api.post('/api/v1/me/change-password',{'currentPassword':TEST_PASSWORD,'newPassword':'Own-chosen-P4ssword-2026'})
    assert changed.status_code==200,changed.content
    assert not api.get('/api/v1/me').json()['mustChangePassword']
    assert api.get('/api/v1/employees').status_code==200


# 13. one address cannot lock an account for everyone
@pytest.mark.django_db
def test_failed_logins_from_one_address_do_not_lock_out_another(factory):
    user,_,_=factory('ADMIN')
    def attempt(address,password):
        api=API();api.client.defaults['REMOTE_ADDR']=address
        return api.post('/api/v1/auth/login',{'username':user.username,'password':password}).status_code
    assert [attempt('10.8.0.66','wrong') for _ in range(11)]==[401]*10+[429]
    assert attempt('10.8.0.66',TEST_PASSWORD)==429
    assert attempt('10.8.0.10',TEST_PASSWORD)==200


@pytest.mark.django_db
def test_successful_logins_do_not_consume_the_address_budget(factory):
    import hashlib,hmac
    from django.conf import settings
    user,_,_=factory('EMPLOYEE')
    for _ in range(3):
        assert API().post('/api/v1/auth/login',{'username':user.username,'password':TEST_PASSWORD}).status_code==200
    digest=hmac.new(settings.SECRET_KEY.encode(),b'login-ip:127.0.0.1',hashlib.sha256).hexdigest()
    assert m.RateLimit.objects.get(key=digest).count==0


# 14. the MFA start endpoint is limited before the password is checked
@pytest.mark.django_db
def test_mfa_start_cannot_be_used_to_guess_the_password(factory,settings):
    settings.REQUIRE_PASSWORD_CHANGE=False
    _,_,api=factory(ready=False)
    codes=[api.post('/api/v1/me/mfa/start',{'password':'wrong'}).status_code for _ in range(6)]
    assert codes==[400]*5+[429]
    assert api.post('/api/v1/me/mfa/start',{'password':TEST_PASSWORD}).status_code==429


# 9. HR cannot switch off an administrator by archiving the card
@pytest.mark.django_db
def test_hr_cannot_archive_an_administrator(factory,hr):
    factory('ADMIN')
    admin_user,admin_card,_=factory('ADMIN')
    _,_,hr_api=hr
    response=hr_api.post(f'/api/v1/employees/{admin_card.id}/archive',{})
    assert response.status_code==403 and response.json()['code']=='FORBIDDEN'
    admin_user.refresh_from_db();admin_card.refresh_from_db()
    assert admin_user.is_active and admin_card.status=='ACTIVE'


@pytest.mark.django_db
def test_administrator_can_archive_another_administrator(factory):
    _,_,admin_api=factory('ADMIN')
    other,card,_=factory('ADMIN')
    assert admin_api.post(f'/api/v1/employees/{card.id}/archive',{}).status_code==200
    other.refresh_from_db()
    assert not other.is_active


# 16. import does not rewrite an archived card
@pytest.mark.django_db
def test_import_refuses_to_update_an_archived_employee(hr,org):
    _,_,api=hr
    archived=m.Employee.objects.create(display_name='Archived person',position_title='Old title',unit=org[1],office=org[0],status='ARCHIVED')
    f=make_file(hr,[[archived.employee_number,'Archived person','New title',org[1].name,org[0].name]])
    preview=api.post('/api/v1/employees/import/preview',{'fileId':str(f.id)}).json()
    assert {'field':'employeeNumber','code':'EMPLOYEE_ARCHIVED'} in preview['errors'][0]['errors']
    response=api.post(f'/api/v1/employees/import/{preview["id"]}/commit',{'previewHash':preview['previewHash'],'decisions':{'2':'UPDATE'}})
    assert response.status_code==409
    archived.refresh_from_db()
    assert archived.position_title=='Old title' and archived.status=='ARCHIVED'


# 8. ordinary PDFs from Word, Acrobat and scanners
def pdf_with_open_action(action):
    writer=PdfWriter();writer.add_blank_page(width=300,height=300)
    page=writer.pages[0].indirect_reference
    writer._root_object[NameObject('/OpenAction')]=action(page)
    data=io.BytesIO();writer.write(data)
    return data.getvalue()


@pytest.mark.parametrize('action',[
    lambda page:ArrayObject([page,NameObject('/Fit')]),
    lambda page:DictionaryObject({NameObject('/S'):NameObject('/GoTo'),NameObject('/D'):ArrayObject([page,NameObject('/Fit')])}),
])
def test_pdf_that_opens_at_a_page_is_accepted(action):
    assert len(pdf_reader(pdf_with_open_action(action),80).pages)==1


@pytest.mark.parametrize('action',[
    lambda page:DictionaryObject({NameObject('/S'):NameObject('/JavaScript'),NameObject('/JS'):TextStringObject('app.alert(1)')}),
    lambda page:DictionaryObject({NameObject('/S'):NameObject('/Launch'),NameObject('/F'):TextStringObject('cmd.exe')}),
    lambda page:DictionaryObject({NameObject('/S'):NameObject('/GoTo'),NameObject('/D'):ArrayObject([page]),NameObject('/Next'):DictionaryObject({NameObject('/S'):NameObject('/JavaScript')})}),
    lambda page:DictionaryObject({NameObject('/S'):NameObject('/Named'),NameObject('/N'):NameObject('/Print')}),
])
def test_pdf_that_runs_something_on_open_is_still_refused(action):
    with pytest.raises(ProcessingError,match='ACTIVE_CONTENT'):pdf_reader(pdf_with_open_action(action),80)


# 15. readiness does not repeat the expensive check on every call
@pytest.mark.django_db
def test_readiness_reuses_a_recent_answer(settings,monkeypatch):
    from django.test import Client
    calls=[]
    def checks():
        calls.append(1);return {'database':True}
    settings.PRODUCTION=True;settings.READINESS_CACHE_SECONDS=10
    monkeypatch.setattr('portal.operational.check_runtime',checks)
    assert [Client().get('/api/health/ready').status_code for _ in range(5)]==[200]*5
    assert len(calls)==1
