import { SourceReview } from '@/components/media/SourceReview';
import { MyDramas } from '@/components/media/MyDramas';
import React from 'react';
import { HashRouter, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { AppProvider, getAccountSessionKey, useApp } from '@/state/appStore';
import { AppShell } from '@/components/layout/AppShell';
import { HomePage } from '@/pages/HomePage';
import { LibraryPage } from '@/pages/LibraryPage';
import { FacetsPage } from '@/pages/FacetsPage';
import { ActorsPage } from '@/pages/ActorsPage';
import { ActorDetailPage } from '@/pages/ActorDetailPage';
import { DiscoverPage } from '@/pages/DiscoverPage';
import { RadarPage } from '@/pages/RadarPage';
import { RadarShelf } from '@/components/RadarShelf';
import { ShortsPage } from '@/pages/ShortsPage';
import { MinePage, PreferencesPage } from '@/pages/MinePage';
import { DetailPage } from '@/pages/DetailPage';
import { PlayerPage } from '@/pages/PlayerPage';
import { StoryModePage } from '@/pages/StoryModePage';
import { AdminConsolePage } from '@/pages/AdminConsolePage';
import { AdvancedFilterPage } from '@/pages/AdvancedFilterPage';

import { DownloadsPage } from '@/components/downloads/DownloadsPage';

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
            <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/library" element={<LibraryPage />} />
              <Route path="/library/picks" element={<RadarPage />} />
              <Route path="/library/source-review" element={<SourceReview />} />
              <Route path="/library/dramas/:series" element={<MyDramas />} />
              <Route path="/library/dramas" element={<MyDramas />} />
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
              <Route path="/advanced-filter" element={<AdvancedFilterPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </AppShell>
        </HashRouter>
      </AppProvider>
    </QueryClientProvider>
  </ErrorBoundary>
);

export default App;
