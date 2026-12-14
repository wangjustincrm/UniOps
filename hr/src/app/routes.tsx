import type { RouteDef } from '@uniops/shell'
import TodoPage from '@/pages/performance/TodoPage'
import MyReviewsPage from '@/pages/performance/MyReviewsPage'
import TeamPage from '@/pages/performance/TeamPage'
import ProbationPage from '@/pages/performance/ProbationPage'
import ReviewPage from '@/pages/performance/ReviewPage'
import FormsPage from '@/pages/performance/FormsPage'
import CyclesPage from '@/pages/performance/CyclesPage'
import CyclePage from '@/pages/performance/CyclePage'
import OverduePage from '@/pages/performance/OverduePage'
import GrantsPage from '@/pages/performance/GrantsPage'
import SharedPage from '@/pages/performance/SharedPage'
import HistoryPage from '@/pages/performance/HistoryPage'

// HR module routes. Performance Review is the first feature; Staff and Org
// Chart move in later (design D2), each as its own /<feature>/… group.
export const hrRoutes: RouteDef[] = [
  { path: '/performance/todo', element: <TodoPage />, tab: { title: 'To do', icon: 'ListTodo', keyStrategy: 'static' } },
  { path: '/performance/mine', element: <MyReviewsPage />, tab: { title: 'My reviews', icon: 'User', keyStrategy: 'static' } },
  { path: '/performance/team', element: <TeamPage />, tab: { title: 'My team', icon: 'Users', keyStrategy: 'static' } },
  // Its own tab (not ?view=): a department manager's weekly overdue task links here.
  {
    path: '/performance/team/overdue', element: <TeamPage initial="overdue" />,
    tab: { title: 'Department overdue', icon: 'AlarmClock', keyStrategy: 'static' },
  },
  { path: '/performance/probation', element: <ProbationPage />, tab: { title: 'Probation', icon: 'CalendarClock', keyStrategy: 'static' } },
  { path: '/performance/cycles', element: <CyclesPage />, tab: { title: 'Cycles', icon: 'CalendarRange', keyStrategy: 'static' } },
  {
    path: '/performance/cycles/:id', element: <CyclePage />,
    tab: { title: 'Cycle', icon: 'CalendarRange', keyStrategy: 'param', paramName: 'id' },
  },
  { path: '/performance/overdue', element: <OverduePage />, tab: { title: 'Overdue', icon: 'AlarmClock', keyStrategy: 'static' } },
  { path: '/performance/access', element: <GrantsPage />, tab: { title: 'Viewer access', icon: 'KeyRound', keyStrategy: 'static' } },
  { path: '/performance/shared', element: <SharedPage />, tab: { title: 'Shared with me', icon: 'Eye', keyStrategy: 'static' } },
  {
    path: '/performance/employees/:id', element: <HistoryPage />,
    tab: { title: 'History', icon: 'History', keyStrategy: 'param', paramName: 'id' },
  },
  { path: '/performance/forms', element: <FormsPage />, tab: { title: 'Forms', icon: 'FileText', keyStrategy: 'static' } },
  {
    path: '/performance/reviews/:id', element: <ReviewPage />,
    tab: { title: 'Review', icon: 'ClipboardCheck', keyStrategy: 'param', paramName: 'id' },
  },
]
