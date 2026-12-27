import { defineTheme } from "@astryxdesign/core/theme";

// Token pairs are [light, dark].
export const verishiftTheme = defineTheme({
  name: "verishift",
  tokens: {
    "--color-accent": ["#0b0c0d", "#f4f4f1"],
    "--color-on-accent": ["#ffffff", "#0b0c0d"],
    "--color-background-body": ["#fdfdfc", "#0f1011"],
    "--color-background-surface": ["#ffffff", "#17181a"],
    "--color-text-primary": ["#0b0c0d", "#f0f0ec"],
    "--color-text-secondary": ["#4b4f55", "#a9adb2"],
    "--color-border": ["#d9dadc", "#303336"],
    "--radius-element": "999px",
    "--radius-inner": "999px",
  },
});
