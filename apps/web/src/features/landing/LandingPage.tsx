import '@fontsource/instrument-serif/400.css';
import '@fontsource/instrument-serif/400-italic.css';
import '@fontsource/ibm-plex-mono/400.css';
import '@fontsource/ibm-plex-mono/500.css';
import '@fontsource/ibm-plex-mono/600.css';
import '@fontsource/ibm-plex-mono/700.css';
import { SkipLink } from '../../components/layout/SkipLink';
import { LandingFooter } from './LandingFooter';
import { LandingHeader } from './LandingHeader';
import { HairlineDivider } from './primitives';
import { EvidenceSection } from './sections/EvidenceSection';
import { FaqSection } from './sections/FaqSection';
import { FinalCtaSection } from './sections/FinalCtaSection';
import { HeroSection } from './sections/HeroSection';
import { JourneySection } from './sections/JourneySection';
import { MetricsSection } from './sections/MetricsSection';
import { PerspectivesSection } from './sections/PerspectivesSection';
import { ProfilesSection } from './sections/ProfilesSection';
import { Ribbons } from './sections/Ribbons';
import { ScoreDefinitionSection } from './sections/ScoreDefinitionSection';
import { WorkspaceSection } from './sections/WorkspaceSection';

/**
 * Public landing page: a faithful React port of the approved dark editorial template
 * (design/redesign/landing). Dark only, static demo content, no API calls.
 */
export function LandingPage() {
  return (
    <div className="lp-root min-h-dvh overflow-x-clip bg-lp-canvas font-sans leading-normal text-lp-ink antialiased">
      <SkipLink />
      <LandingHeader />
      <main id="main" tabIndex={-1} className="outline-none">
        <HeroSection />
        <HairlineDivider />
        <MetricsSection />
        <HairlineDivider />
        <WorkspaceSection />
        <HairlineDivider />
        <ProfilesSection />
        <HairlineDivider />
        <EvidenceSection />
        <Ribbons />
        <JourneySection />
        <HairlineDivider />
        <ScoreDefinitionSection />
        <HairlineDivider />
        <PerspectivesSection />
        <HairlineDivider />
        <FaqSection />
        <HairlineDivider />
        <FinalCtaSection />
      </main>
      <HairlineDivider />
      <LandingFooter />
    </div>
  );
}
