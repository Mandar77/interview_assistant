/**
 * App.tsx - Main Application with Routes
 * Location: frontend/src/App.tsx
 *
 * Two surfaces share one app:
 *  - Anonymous mock-interview flow (original, unauthenticated): / /interview /results
 *  - Authenticated hiring platform (Phase 9+): employer + candidate portals
 */

import { BrowserRouter, Routes, Route } from "react-router-dom";
import { AuthProvider } from "./auth/AuthContext";
import ProtectedRoute from "./auth/ProtectedRoute";
import { ThemeProvider } from "./theme/ThemeProvider";
import ErrorBoundary from "./ui/ErrorBoundary";

// Original (anonymous) mock-interview flow
import HomePage from "./pages/HomePage";
import LegalPage from "./pages/LegalPage";
import InterviewRoom from "./pages/InterviewRoom";
import ResultsDashboard from "./pages/ResultsDashboard";
import AudioTestPage from "./pages/AudioTestPage";
import AnalyticsDashboard from "./pages/AnalyticsDashboard";

// Platform (Phase 9+)
import AuthPage from "./pages/AuthPage";
import EmployerDashboard from "./pages/employer/EmployerDashboard";
import AssessmentBuilder from "./pages/employer/AssessmentBuilder";
import RecruiterPanel from "./pages/employer/RecruiterPanel";
import InsightsPage from "./pages/employer/InsightsPage";
import TeamPage from "./pages/employer/TeamPage";
import CultureScraper from "./pages/employer/CultureScraper";
import SchedulerPage from "./pages/employer/SchedulerPage";
import CandidateWorkspace from "./pages/candidate/CandidateWorkspace";
import AttemptRunner from "./pages/candidate/AttemptRunner";
import AccountPage from "./pages/AccountPage";

function App() {
  return (
    <ErrorBoundary>
      <ThemeProvider>
        <AuthProvider>
          <BrowserRouter>
        <Routes>
          {/* Anonymous mock-interview flow (unchanged) */}
          <Route path="/" element={<HomePage />} />
          {/* Public and unauthenticated by design: a privacy notice behind
              a login is not a privacy notice. */}
          <Route path="/privacy" element={<LegalPage />} />
          <Route path="/terms" element={<LegalPage />} />
          <Route path="/interview" element={<InterviewRoom />} />
          <Route path="/results" element={<ResultsDashboard />} />
          <Route path="/audio-test" element={<AudioTestPage />} />
          <Route path="/progress" element={<AnalyticsDashboard />} />

          {/* Auth */}
          <Route path="/login" element={<AuthPage initialMode="login" />} />
          <Route path="/signup" element={<AuthPage initialMode="signup" />} />

          {/* Employer portal */}
          <Route
            path="/employer"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <EmployerDashboard />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/assessments/:id"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <AssessmentBuilder />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/recruiter"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <RecruiterPanel />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/team"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <TeamPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/insights"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <InsightsPage />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/culture"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <CultureScraper />
              </ProtectedRoute>
            }
          />
          <Route
            path="/employer/scheduler"
            element={
              <ProtectedRoute roles={["employer_admin", "employer_member"]}>
                <SchedulerPage />
              </ProtectedRoute>
            }
          />

          {/* Account and data rights — any signed-in role */}
          <Route
            path="/account"
            element={
              <ProtectedRoute>
                <AccountPage />
              </ProtectedRoute>
            }
          />

          {/* Candidate workspace */}
          <Route
            path="/workspace"
            element={
              <ProtectedRoute roles={["candidate"]}>
                <CandidateWorkspace />
              </ProtectedRoute>
            }
          />
          <Route
            path="/workspace/attempt/:assignmentId"
            element={
              <ProtectedRoute roles={["candidate"]}>
                <AttemptRunner />
              </ProtectedRoute>
            }
          />
          </Routes>
          </BrowserRouter>
        </AuthProvider>
      </ThemeProvider>
    </ErrorBoundary>
  );
}

export default App;
