// Side-effect module: import it FIRST in the app entry so window errors, unhandled rejections
// and failed script/stylesheet loads are reported from the start (see error-reporting.ts).
import { installErrorReporting } from './error-reporting';

installErrorReporting();
