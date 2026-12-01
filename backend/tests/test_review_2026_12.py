"""Regressions found in the code review after the December 2026 audit (release 0.3.0-rc.15)."""
import pytest

from portal import models as m
from .test_imports import make_file


# An import file that names one card twice would fail on commit with a misleading STALE_IMPORT_PREVIEW.
@pytest.mark.django_db
def test_import_reports_a_repeated_employee_number_in_the_preview(hr,org):
    _,_,api=hr
    card=m.Employee.objects.create(display_name='Repeated person',position_title='Old title',unit=org[1],office=org[0])
    f=make_file(hr,[[card.employee_number,'Repeated person','First title',org[1].name,org[0].name],
                    [card.employee_number,'Repeated person','Second title',org[1].name,org[0].name]])
    preview=api.post('/api/v1/employees/import/preview',{'fileId':str(f.id)}).json()
    assert preview['errors']==[{'row':3,'errors':[{'field':'employeeNumber','code':'DUPLICATE_IN_FILE'}]}]
    response=api.post(f'/api/v1/employees/import/{preview["id"]}/commit',{'previewHash':preview['previewHash'],'decisions':{'2':'UPDATE','3':'UPDATE'}})
    assert response.status_code==409 and response.json()['code']=='IMPORT_HAS_ERRORS'
    card.refresh_from_db()
    assert card.position_title=='Old title'


# Linking a card that already belongs to another account returned a generic CONFLICT.
@pytest.mark.django_db
def test_a_linked_card_cannot_be_linked_to_a_second_account(factory):
    _,_,admin_api=factory('ADMIN')
    owner,card,_=factory('EMPLOYEE')
    other,_,_=factory('EMPLOYEE',linked=False)
    response=admin_api.patch(f'/api/v1/admin/users/{other.pk}',{'employeeId':str(card.id)})
    assert response.status_code==409 and response.json()['code']=='EMPLOYEE_ALREADY_LINKED'
    assert m.UserAccount.objects.get(user=other).employee_id is None
    # The account that already holds the card may keep it.
    assert admin_api.patch(f'/api/v1/admin/users/{owner.pk}',{'employeeId':str(card.id)}).status_code==200
