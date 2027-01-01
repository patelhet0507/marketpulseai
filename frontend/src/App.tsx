import { Route, Routes } from "react-router-dom";
import { ProtectedRoute } from "@/components/layout/protected-route";
import { AppShell } from "@/components/layout/app-shell";
import AccuracyTrackerPage from "@/pages/accuracy-tracker-page";
import BacktestingPage from "@/pages/backtesting-page";
import BreakingNewsPage from "@/pages/breaking-news-page";
import ColabPanelPage from "@/pages/colab-panel-page";
import ConnectorHealthPage from "@/pages/connector-health-page";
import EventDetailPage from "@/pages/event-detail-page";
import FeedPage from "@/pages/feed-page";
import ForgotPasswordPage from "@/pages/forgot-password-page";
import ForbiddenPage from "@/pages/forbidden-page";
import LoginPage from "@/pages/login-page";
import MarketsPage from "@/pages/markets-page";
import ModelLabPage from "@/pages/model-lab-page";
import NotFoundPage from "@/pages/not-found-page";
import NotificationsPage from "@/pages/notifications-page";
import AdminPage from "@/pages/admin-page";
import OperationsPage from "@/pages/operations-page";
import OverviewPage from "@/pages/overview-page";
import PredictionCentrePage from "@/pages/prediction-centre-page";
import PredictionDetailPage from "@/pages/prediction-detail-page";
import RegisterPage from "@/pages/register-page";
import ResetPasswordPage from "@/pages/reset-password-page";
import ReviewPage from "@/pages/review-page";
import SettingsPage from "@/pages/settings-page";
import SourcesPage from "@/pages/sources-page";
import StockDetailPage from "@/pages/stock-detail-page";
import StockExplorerPage from "@/pages/stock-explorer-page";
import TelegramPage from "@/pages/telegram-page";
import WatchlistsPage from "@/pages/watchlists-page";
import ScalperPage from "@/pages/scalper-page";
import SignalsPage from "@/pages/signals-page";
import { AuthProvider } from "@/lib/auth";
import { ToastProvider } from "@/components/feedback/toast";
import { ConfirmProvider } from "@/components/feedback/modal";
import { ErrorBoundary } from "@/components/feedback/error-boundary";

export default function App() {
  return (
    <ErrorBoundary scope="app">
      <ToastProvider>
        <ConfirmProvider>
          <AuthProvider>
            <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route element={<ProtectedRoute />}>
          <Route element={<AppShell />}>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/feed" element={<FeedPage />} />
            <Route path="/events/:eventId" element={<EventDetailPage />} />
            <Route path="/breaking" element={<BreakingNewsPage />} />
            <Route path="/markets" element={<MarketsPage />} />
            <Route path="/signals" element={<SignalsPage />} />
            <Route path="/scalper" element={<ScalperPage />} />
            <Route path="/stocks" element={<StockExplorerPage />} />
            <Route path="/stocks/:instrumentId" element={<StockDetailPage />} />
            <Route element={<ProtectedRoute permission="watchlists:manage" />}>
              <Route path="/watchlists" element={<WatchlistsPage />} />
            </Route>
            <Route path="/predictions" element={<PredictionCentrePage />} />
            <Route path="/predictions/:predictionId" element={<PredictionDetailPage />} />
            <Route path="/models" element={<ModelLabPage />} />
            <Route path="/colab" element={<ColabPanelPage />} />
            <Route path="/backtesting" element={<BacktestingPage />} />
            <Route path="/accuracy" element={<AccuracyTrackerPage />} />
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/health" element={<ConnectorHealthPage />} />
            <Route element={<ProtectedRoute permission="audit:read" />}>
              <Route path="/operations" element={<OperationsPage />} />
            </Route>
            <Route element={<ProtectedRoute permission="users:manage" />}>
              <Route path="/admin" element={<AdminPage />} />
            </Route>
            <Route path="/forbidden" element={<ForbiddenPage />} />
            <Route element={<ProtectedRoute permission="events:manage" />}>
              <Route path="/review" element={<ReviewPage />} />
            </Route>
            <Route path="/notifications" element={<NotificationsPage />} />
            <Route path="/telegram" element={<TelegramPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Route>
        </Route>
      </Routes>
          </AuthProvider>
        </ConfirmProvider>
      </ToastProvider>
    </ErrorBoundary>
  );
}
