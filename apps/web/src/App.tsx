import React, { Suspense, lazy } from 'react';
import { HashRouter, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { AppProvider, getAccountSessionKey, useApp } from '@/state/appStore';
import { AppShell } from '@/components/layout/AppShell';
import { HomePage } from '@/pages/HomePage';
import { LibraryPage } from '@/pages/LibraryPage';
import { DetailPage } from '@/pages/DetailPage';

const FacetsPage = lazy(() => import('@/pages/FacetsPage').then((m) => ({ default: m.FacetsPage })));
const ActorsPage = lazy(() => import('@/pages/ActorsPage').then((m) => ({ default: m.ActorsPage })));
const ActorDetailPage = lazy(() => import('@/pages/ActorDetailPage').then((m) => ({ default: m.ActorDetailPage })));
const DiscoverPage = lazy(() => import('@/pages/DiscoverPage').then((m) => ({ default: m.DiscoverPage })));
const RadarPage = lazy(() => import('@/pages/RadarPage').then((m) => ({ default: m.RadarPage })));
const RadarShelf = lazy(() => import('@/components/RadarShelf').then((m) => ({ default: m.RadarShelf })));
const ShortsPage = lazy(() => import('@/pages/ShortsPage').then((m) => ({ default: m.ShortsPage })));
const MinePage = lazy(() => import('@/pages/MinePage').then((m) => ({ default: m.MinePage })));
const PreferencesPage = lazy(() => import('@/pages/MinePage').then((m) => ({ default: m.PreferencesPage })));
const PlayerPage = lazy(() => import('@/pages/PlayerPage').then((m) => ({ default: m.PlayerPage })));
const StoryModePage = lazy(() => import('@/pages/StoryModePage').then((m) => ({ default: m.StoryModePage })));
const AdminConsolePage = lazy(() => import('@/pages/AdminConsolePage').then((m) => ({ default: m.AdminConsolePage })));
const AdvancedFilterPage = lazy(() => import('@/pages/AdvancedFilterPage').then((m) => ({ default: m.AdvancedFilterPage })));
const DownloadsPage = lazy(() => import('@/components/downloads/DownloadsPage').then((m) => ({ default: m.DownloadsPage })));
const SourceReview = lazy(() => import('@/components/media/SourceReview').then((m) => ({ default: m.SourceReview })));
const DramasPage = lazy(() => import('@/pages/DramasPage').then((m) => ({ default: m.DramasPage })));
const InfluencersPage = lazy(() => import('@/pages/InfluencersPage').then((m) => ({ default: m.InfluencersPage })));
const FeedbackPage = lazy(() => import('@/pages/FeedbackPage').then((m) => ({ default: m.FeedbackPage })));

const RouteFallback: React.FC = () => (
  <div className="min-h-[45vh] flex items-center justify-center text-xs text-white/45">
    正在加载页面…
  </div>
);

function DownloadsRoute() {
  const { authUser, transportCfg } = useApp();
  const navigate = useNavigate();
  const owner = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  return <DownloadsPage key={JSON.stringify([owner, transportCfg.serverBase])}
    onBack={() => window.history.state?.idx > 0 ? navigate(-1) : navigate('/radar', { replace: true })} />;
}

function PreferencesRoute() {
  const { authUser, transportCfg } = useApp();
  const owner = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  return <PreferencesPage key={JSON.stringify([owner, transportCfg.serverBase])} />;
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 120_000,
      gcTime: 15 * 60_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export const App: React.FC = () => (
  <ErrorBoundary>
    <QueryClientProvider client={queryClient}>
      <AppProvider>
        <HashRouter>
          <AppShell>
            <Suspense fallback={<RouteFallback />}>
              <Routes>
                <Route path="/" element={<HomePage />} />
                <Route path="/library" element={<LibraryPage />} />
                <Route path="/library/picks" element={<RadarPage />} />
                <Route path="/library/source-review" element={<SourceReview />} />
                <Route path="/dramas/:series" element={<DramasPage />} />
                <Route path="/dramas" element={<DramasPage />} />
                <Route path="/library/dramas/:series" element={<DramasPage />} />
                <Route path="/library/dramas" element={<DramasPage />} />
                <Route path="/influencers" element={<InfluencersPage />} />
                <Route path="/facets" element={<FacetsPage />} />
                <Route path="/actors" element={<ActorsPage />} />
                <Route path="/actors/:id" element={<ActorDetailPage />} />
                <Route path="/discover" element={<DiscoverPage />} />
                <Route path="/radar" element={<RadarPage />} />
                <Route path="/downloads" element={<DownloadsRoute />} />
                <Route path="/radar/shelf" element={<RadarShelf />} />
                <Route path="/shorts" element={<ShortsPage />} />
                <Route path="/mine" element={<MinePage />} />
                <Route path="/preferences" element={<PreferencesRoute />} />
                <Route path="/item/:id" element={<DetailPage />} />
                <Route path="/play/:id" element={<PlayerPage />} />
                <Route path="/story/:id" element={<StoryModePage />} />
                <Route path="/admin" element={<AdminConsolePage />} />
                <Route path="/feedback" element={<FeedbackPage />} />
                <Route path="/advanced-filter" element={<AdvancedFilterPage />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </AppShell>
        </HashRouter>
      </AppProvider>
    </QueryClientProvider>
  </ErrorBoundary>
);

export default App;
