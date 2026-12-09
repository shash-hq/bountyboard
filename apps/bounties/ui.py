"""Presentation constants shared by templates and tests. No behaviour."""
from .models import Category

# The one place the category colours are defined for Python. static/css/tokens.css repeats them as
# --cat-* custom properties (CSS cannot import Python); a test fails if the two ever differ.
CATEGORY_COLORS = {
    Category.TECH: "#B9C7E4",
    Category.DESIGN: "#D9C6E8",
    Category.WRITING: "#EBCB7E",
    Category.ACADEMICS: "#BFD6BC",
    Category.ERRANDS: "#F0C9A6",
    Category.OTHER: "#DCDCD8",
}
