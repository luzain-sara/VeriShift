import SwitchButton from "../components/kokonutui/switch-button";
import { toggleTheme, useTheme } from "../theme";

export function ThemeToggle() {
  const mode = useTheme();
  const label = mode === "dark" ? "Switch to light theme" : "Switch to dark theme";
  return <SwitchButton size="sm" showLabel={false} theme={mode} onThemeChange={toggleTheme} aria-label={label} title={label} />;
}
