"""Application identity, themes and supported font sizes."""
APP_NAME = "DesktopStickyTranslator"

SIZE_CHOICES = [9, 10, 11, 12, 13, 14]

THEMES = {
    "亮色": dict(bg="#FAF8F3", header="#FAF8F3", header_fg="#342F29",
                 item="#F7F5F0", hover="#EFEAE1", fg="#332F2B",
                 ring="#BC893D", track="#DED8CE", tool="#655F55",
                 paper="#FDFBF6", card_border="#E2DDD3", paper_edge="#D5CEC0",
                 paper_back="#EAE5DA", paper_middle="#F1EDE4",
                 paper_spine="#E2DCCE", paper_stack_edge="#D0C8B9",
                 sub="#6E6A5E", accent="#F7A523", border="#D6D0C4",
                 panel="#F5F3EE", accent_text="#F7A523", on_accent="#302919"),
    "暗色": dict(bg="#222224", header="#222224", header_fg="#F6F2E9",
                 item="#2D3239", hover="#343332", fg="#EAE7E0",
                 ring="#DCA758", track="#504D48", tool="#BBB8B1",
                 paper="#33383F", card_border="#3E444D", paper_edge="#48505A",
                 paper_back="#262B32", paper_middle="#2C3138",
                 paper_spine="#3A4048", paper_stack_edge="#48505A",
                 sub="#ABA8A1", accent="#F7A523", border="#48505A",
                 panel="#2A2E34", accent_text="#F7A523", on_accent="#252A30"),
}
