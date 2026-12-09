from datetime import datetime
from decimal import Decimal

from ninja import Schema
from pydantic import EmailStr, Field

from tutorconnect.schemas import file_url


class StudentProfileOut(Schema):
    grade: str
    school: str
    board: str
    parent_name: str
    parent_phone: str
    parent_email: str
    address: str
    monthly_fee: Decimal
    notes: str
    performance_score: Decimal | None
    category: str
    performance_updated_at: datetime | None


class StudentProfileIn(Schema):
    grade: str = ""
    school: str = ""
    board: str = ""
    parent_name: str = ""
    parent_phone: str = ""
    parent_email: EmailStr | None = None
    address: str = ""
    monthly_fee: Decimal = Field(Decimal("0"), ge=0)
    notes: str = ""


class StudentProfilePatch(Schema):
    grade: str | None = None
    school: str | None = None
    board: str | None = None
    parent_name: str | None = None
    parent_phone: str | None = None
    parent_email: EmailStr | None = None
    address: str | None = None
    monthly_fee: Decimal | None = Field(None, ge=0)
    notes: str | None = None


class MeOut(Schema):
    id: int
    email: str
    first_name: str
    last_name: str
    full_name: str
    role: str
    phone_number: str | None
    profile_pic: str | None
    date_joined: datetime
    student_profile: StudentProfileOut | None = None

    @staticmethod
    def resolve_full_name(obj):
        return obj.get_full_name()

    @staticmethod
    def resolve_phone_number(obj):
        return str(obj.phone_number) if obj.phone_number else None

    @staticmethod
    def resolve_profile_pic(obj, context):
        return file_url(obj.profile_pic, context)

    @staticmethod
    def resolve_student_profile(obj):
        return getattr(obj, "student_profile", None) if obj.role == "STUDENT" else None


class LoginIn(Schema):
    email: EmailStr
    password: str


class TokenPair(Schema):
    access: str
    refresh: str


class LoginOut(TokenPair):
    user: MeOut


class RefreshIn(Schema):
    refresh: str


class ForgotPasswordIn(Schema):
    email: EmailStr


class SetPasswordIn(Schema):
    uidb64: str
    token: str
    password: str
    confirm_password: str


class ChangePasswordIn(Schema):
    current_password: str
    new_password: str


class SubjectIn(Schema):
    name: str = Field(..., min_length=1, max_length=100)


class SubjectOut(Schema):
    id: int
    name: str
    slug: str | None
    owner: int = Field(..., alias="owner_id")


class CertificationOut(Schema):
    id: int
    title: str
    file: str | None
    owner: int = Field(..., alias="owner_id")

    @staticmethod
    def resolve_file(obj, context):
        return file_url(obj.file, context)
