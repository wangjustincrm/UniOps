"""Import every model module so Base.metadata is fully populated.

Alembic's env.py and the test suite's `Base.metadata.create_all` both rely on
this module having imported every model — one that is not reachable from here
is silently absent from migrations and from the test schema.
"""
from app.models.area_owner import AreaOwner  # noqa: F401
from app.models.action import Action, ActionUpdate, ActionVerification  # noqa: F401
from app.models.asset import AssetInspection, AssetStatusEvent, SafetyAsset  # noqa: F401
from app.models.chemical import Chemical, SafetyDataSheet  # noqa: F401
from app.models.communication import Communication  # noqa: F401
from app.models.course import CourseDelivery, CourseEnrolment  # noqa: F401
from app.models.document import DocumentAcknowledgement, SafetyDocument  # noqa: F401
from app.models.drill import Drill, DrillParticipant  # noqa: F401
from app.models.config import EhsConfig, Holiday  # noqa: F401
from app.models.equipment import Equipment  # noqa: F401
from app.models.expiry_notice import CertExpiryNotice, CertExpiryRule  # noqa: F401
from app.models.feedback import Feedback  # noqa: F401
from app.models.first_aid import FirstAidLog  # noqa: F401
from app.models.form import (  # noqa: F401
    FormAnswer, FormAttachment, FormSubmission, FormTemplate, FormVersion,
)
from app.models.hazard import Hazard, Jsa, JsaSignoff, JsaStep  # noqa: F401
from app.models.jhsc import (  # noqa: F401
    JhscAttendance, JhscMeeting, JhscMember, JhscRecommendation,
)
from app.models.hours import HoursWorked  # noqa: F401
from app.models.incident import (  # noqa: F401
    Cause, Incident, IncidentAttachment, IncidentEvent, IncidentInvestigation, IncidentPerson,
)
from app.models.label import ChemicalLabel  # noqa: F401
from app.models.medical import IncidentMedical  # noqa: F401
from app.models.mirrors import (  # noqa: F401
    CompanyConfig, Department, Location, Task, User,
)
from app.models.schedule import FormSchedule, FormScheduleRun  # noqa: F401
from app.models.permit import (  # noqa: F401
    LotoPoint, LotoWorker, Permit, PermitEntry, PermitGasReading, PermitSignature, PermitType,
)
from app.models.quiz import Quiz, QuizAttempt, QuizQuestion  # noqa: F401
from app.models.risk import RiskAssessment, RiskLikelihood, RiskSeverity  # noqa: F401
from app.models.food_safety import FoodSafetyAssessment  # noqa: F401
from app.models.rtw import RtwCheckin, RtwPlan  # noqa: F401
from app.models.statutory import StatutoryDeadline  # noqa: F401
from app.models.toolbox import TbtDelivery, TbtSignature, ToolboxTalk  # noqa: F401
from app.models.training import Course, TrainingRecord, WorkerCertification  # noqa: F401
from app.models.vocabulary import Vocabulary, VocabularyItem  # noqa: F401
from app.models.worker import (  # noqa: F401
    JobPosition, PositionRequirement, WorkerPosition, WorkerProfile,
)
from app.models.news import NewsItem  # noqa: F401,E402
from app.models.reassignment import Reassignment  # noqa: F401,E402
from app.models.incident_type import CustomIncidentType  # noqa: F401,E402
from app.models.record_attachment import RecordAttachment  # noqa: F401,E402
from app.models.seen import SeenBaseline, SeenMark  # noqa: F401,E402
