// Guided tour content. Data, not logic: each step names the route to show,
// an optional CSS selector to spotlight (steps whose target is missing --
// a page still loading, a badge that only exists while a job runs -- fall
// back to a centred card instead of failing), and an optional WIKI entry
// id for "Learn more". Keep `text` to what a first-time user needs in ten
// seconds; the WIKI is the long answer.
//
// Selectors use data-tour attributes on the nav links (App.jsx) and stable
// existing class names. Add a data-tour attribute rather than depending on
// layout-specific selectors when a new step needs a target.

// Bumped to v2 when the tour grew (Health tabs, eating targets, planning with another assistant) so everyone sees it once more.
export const TOUR_STORAGE_KEY = "chef.tour.done.v2";
export const TOUR_START_EVENT = "chef:start-tour";

export const TOUR_STEPS = [
  {
    id: "welcome",
    route: "/",
    title: "Welcome to Chef",
    text:
      "Chef plans your household's meals around what is already in your kitchen, your dietary needs and your " +
      "health goals. This 2-minute tour shows where everything is. You can leave any time (Esc) and replay it " +
      "from the Tour button in the header.",
    wiki: "overview",
  },
  {
    id: "home",
    route: "/",
    target: '[data-tour="nav-home"]',
    title: "Home: what needs attention today",
    text:
      "Tonight's meal (with a one-tap \"We made this\" that updates your inventory), food about to expire, " +
      "and your health snapshot. Start here each day.",
    wiki: "expiration-urgency",
  },
  {
    id: "inventory",
    route: "/inventory",
    target: '[data-tour="nav-inventory"]',
    title: "Inventory: what you have",
    text:
      "Add food by typing, scanning a barcode, photographing a shelf or a receipt, or importing an order " +
      "history. The more Chef knows is in the kitchen, the better it plans.",
    wiki: "inventory-intake",
  },
  {
    id: "recipes",
    route: "/recipes",
    target: '[data-tour="nav-recipes"]',
    title: "Recipes: your cookbook",
    text:
      "Import from a web page, PDF, photo or a bookmarks export, or write your own. Imports are always a " +
      "preview you review before saving. Open a recipe and press Cook for step-by-step cook mode with timers.",
    wiki: "recipe-import",
  },
  {
    id: "meal-plan",
    route: "/meal-plan",
    target: '[data-tour="nav-meal-plan"]',
    title: "Meal Plan: the week ahead",
    text:
      "Generate a week of meals from your inventory, restrictions and preferences, review it, then confirm " +
      "each meal as you cook it. Confirming removes the ingredients from inventory (and Undo puts them back).",
    wiki: "meal-plan-generation",
  },
  {
    id: "gemini",
    route: "/meal-plan",
    target: '[data-tour="gemini-panel"]',
    title: "Plan with Gemini (or another assistant)",
    text:
      "Copy a brief of your household into Gemini -- restrictions first, then each person's targets and what is " +
      "in the pantry -- ask for a plan, and paste its reply here. You review it before anything is saved, and " +
      "every ingredient is checked against your restrictions.",
    wiki: "external-plan",
  },
  {
    id: "dining",
    route: "/dining",
    target: '[data-tour="nav-dining"]',
    title: "Dining Out",
    text: "Find nearby restaurants and get help choosing dishes that fit your household's restrictions and goals.",
    wiki: "dining-out",
  },
  {
    id: "health",
    route: "/health",
    target: '[data-tour="nav-health"]',
    title: "Health: members, numbers, trends",
    text:
      "Set up each household member, log weight and lab results, and watch trends. Upload a lab report (PDF, " +
      "photo or CSV) and Chef reads the numbers into a preview you check before anything is saved.",
    wiki: "bloodwork-import",
  },
  {
    id: "health-tabs",
    route: "/health",
    target: '[data-tour="health-tabs"]',
    title: "Health has five tabs",
    text:
      "Overview: every test by person with its date (N/A where nothing is recorded, highlights outside the " +
      "typical range). Log & trends: type results in and watch charts. Import results: lab PDFs, photos or CSVs, " +
      "with a check that the report is for the right person and no duplicates. Household: members and " +
      "preferences. Knowledge files: reference material for the planner.",
    wiki: "results-overview",
  },
  {
    id: "member-targets",
    route: "/health",
    target: '[data-tour="health-tabs"]',
    title: "Different diets in one household",
    text:
      "On the Household tab, edit a member to give them their own eating pattern, a daily net-carb limit and " +
      "notes. The planner shares one main meal where it can and adds small per-person adjustments where it " +
      "cannot, and the meal plan checks net carbs day by day.",
    wiki: "member-targets",
  },
  {
    id: "settings",
    route: "/settings",
    target: '[data-tour="nav-settings"]',
    title: "Settings: AI models, keys, backups",
    text:
      "Under AI & Models you pick which Ollama model does each job from a list of what is installed -- no " +
      "typing model names. This is also where integrations, appearance, HTTPS, the optional password and " +
      "backups live.",
    wiki: "models-and-prompts",
  },
  {
    id: "chat",
    route: "/settings",
    target: ".chat-widget-toggle",
    title: "Chat with the Chef",
    text:
      "Ask what to cook, tell it what you ate, or have it add items. It proposes changes and you confirm " +
      "them -- it never edits your data silently.",
    wiki: "chat-and-actions",
  },
  {
    id: "jobs",
    route: "/settings",
    title: "Busy? You will see why",
    text:
      "Anything that asks the AI runs as a background job. A badge appears at the top showing what is " +
      "running, and when another app is using the GPU it says so (\"Waiting for the GPU -- 1 request " +
      "ahead\") so you know it is queued, not stuck.",
    wiki: "background-jobs",
  },
  {
    id: "wiki",
    route: "/wiki",
    target: '[data-tour="nav-wiki"]',
    title: "WIKI: the manual",
    text:
      "Searchable help for every feature, plus first-run setup. Look for the small ? buttons beside " +
      "controls -- they explain that control in a sentence and link here for more.",
    wiki: "first-run-checklist",
  },
];
