"""`/views`: each user's saved views of the lists (design §13.19); `/table-settings`: each list's settings for everyone."""
from app.core.deps import get_uow
from app.platform.table_settings import table_settings_router
from app.platform.views import views_router
from app.services.config.views import SalesTableSettingsService, SalesViewService

router = views_router(SalesViewService, uow=get_uow)
table_settings = table_settings_router(SalesTableSettingsService, uow=get_uow)
