// One theme for the whole page, whatever the system setting. CopilotKit's components go dark when
// an ancestor has the `dark` class; OpenUI's follow this attribute, and the system when it is absent.
export function applyTheme(dark: boolean) {
  const root = document.documentElement;
  root.classList.toggle("dark", dark);
  root.setAttribute("data-openui-theme", dark ? "dark" : "light");
  root.style.colorScheme = dark ? "dark" : "light";
}
