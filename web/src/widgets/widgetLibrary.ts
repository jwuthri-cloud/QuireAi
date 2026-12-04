/** What draws widgets: the manager, the Jupyter widget libraries and their style sheets. One chunk,
 * fetched the first time the kernel has a widget (widgets/link.ts). */

import "@lumino/widgets/style/index.css";
import "@jupyter-widgets/controls/css/widgets-base.css";
import "../styles/widgets.css";

export { WidgetManager } from "./manager";
