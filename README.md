# Exam Management System — Phase 8 dashboard update

Based on the latest inspected GitHub `main` commit:
`9b5e4d11aae99457fc9906044bbb9e27205a3607`
("Redesigned the overall look of the site", 2026-12-09).

## Included files
- `exams/templates/base.html`: retains the latest dark sidebar/topbar shell and restores Profile + Change Password navigation links.
- `exams/templates/exams/dashboard.html`: redesigned teacher/student dashboards, retaining search, teacher status filtering, six-item exam pagination, student attempt history, and attempt-history pagination.
- `views_dashboard.patch`: adds a single aggregate for dashboard metrics and annotates question counts to remove the per-card `exam.questions.count` N+1 query. Summary metrics remain independent of search, status filters, and pagination.

## Apply
From the repository root, copy the two template files into their matching paths, then apply the view patch:

    git apply --check views_dashboard.patch
    git apply views_dashboard.patch

If the patch does not match because your local `views.py` has diverged from GitHub `main`, do not force it. Apply the same small changes manually:
1. Change `from django.db.models import Q` to `from django.db.models import Count, Q`.
2. In `DashboardView`, after selecting the role-scoped `exams` queryset and before applying the search query, add the `dashboard_stats = exams.aggregate(...)` block from the patch.
3. Before pagination, add `exams = exams.annotate(question_count=Count("questions"))`.
4. Add `"dashboard_stats": dashboard_stats` to the context update.
5. The template reads `exam.question_count`, not `exam.questions.count`.

## Verification
Run:

    python manage.py check
    python manage.py test
    python manage.py makemigrations --check --dry-run
    git diff --check

Then manually test teacher/student dashboards, search, teacher status filters, both pagination controls, profile/password navigation, and mobile layout.

No tests were run against your local checkout by generating this bundle. This bundle does not push or commit changes to GitHub.
