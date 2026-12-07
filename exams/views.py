from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView as DjangoPasswordChangeView
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, TemplateView, UpdateView

from .forms import (
    ChoiceForm, CustomLoginForm, CustomPasswordChangeForm, ExamForm,
    QuestionForm, UserProfileForm, UserRegisterForm,
)
from .models import Choice, Exam, ExamAttempt, Question, StudentAnswer


class CustomLoginView(LoginView):
    template_name = "exams/login.html"
    authentication_form = CustomLoginForm


class CustomLogoutView(LogoutView):
    next_page = "login"


def register(request):
    """Public registration always creates a student; staff promotion is admin-only."""
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = UserRegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.is_staff = False
        user.is_superuser = False
        user.save()
        login(request, user)
        return redirect("dashboard")
    return render(request, "exams/register.html", {"form": form})


class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = "exams/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query = self.request.GET.get("q", "").strip()
        status_filter = self.request.GET.get("status", "").strip()

        if self.request.user.is_staff:
            exams = Exam.objects.filter(created_by=self.request.user)
            if status_filter == "published":
                exams = exams.filter(is_published=True)
            elif status_filter == "draft":
                exams = exams.filter(is_published=False)
        else:
            # Students must never see drafts, regardless of query parameters.
            exams = Exam.objects.filter(is_published=True)

        if query:
            exams = exams.filter(Q(title__icontains=query) | Q(description__icontains=query))

        exam_page = Paginator(exams.order_by("-created_at"), 6).get_page(
            self.request.GET.get("page")
        )
        context.update({
            "exams": exam_page,
            "exam_page": exam_page,
            "search_query": query,
            "status_filter": status_filter,
        })

        if not self.request.user.is_staff:
            attempts = (
                ExamAttempt.objects.filter(user=self.request.user)
                .select_related("exam")
                .order_by("-started_at")
            )
            attempt_page = Paginator(attempts, 10).get_page(
                self.request.GET.get("attempt_page")
            )
            context["attempts"] = attempt_page
            context["attempt_page"] = attempt_page
        return context


class ProfileView(LoginRequiredMixin, UpdateView):
    form_class = UserProfileForm
    template_name = "exams/profile.html"

    def get_object(self, queryset=None):
        return self.request.user

    def get_success_url(self):
        return reverse_lazy("profile")

    def form_valid(self, form):
        messages.success(self.request, "Your profile has been updated.")
        return super().form_valid(form)


class AccountPasswordChangeView(LoginRequiredMixin, DjangoPasswordChangeView):
    form_class = CustomPasswordChangeForm
    template_name = "exams/password_change.html"
    success_url = reverse_lazy("password_change_done")

    def form_valid(self, form):
        messages.success(self.request, "Your password has been changed.")
        return super().form_valid(form)


class PasswordChangeDoneView(LoginRequiredMixin, TemplateView):
    template_name = "exams/password_change_done.html"


class TeacherRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Restricts access to staff users; ownership is checked per object as well."""
    def test_func(self):
        return self.request.user.is_staff


class ExamCreateView(TeacherRequiredMixin, CreateView):
    model = Exam
    form_class = ExamForm
    template_name = "exams/exam_form.html"

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("exam_detail", kwargs={"pk": self.object.pk})


class QuestionCreateView(TeacherRequiredMixin, CreateView):
    model = Question
    form_class = QuestionForm
    template_name = "exams/question_form.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.exam = get_object_or_404(Exam, pk=kwargs["pk"], created_by=request.user)
        if self.exam.attempts.exists():
            return HttpResponseForbidden("Exam content cannot be changed after a student starts an attempt.")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.exam = self.exam
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("exam_detail", kwargs={"pk": self.exam.pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["exam"] = self.exam
        return context


class ExamDetailView(LoginRequiredMixin, TemplateView):
    template_name = "exams/exam_detail.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.exam = get_object_or_404(Exam, pk=kwargs["pk"])
        if not request.user.is_staff or self.exam.created_by_id != request.user.pk:
            return HttpResponseForbidden("You do not have permission to manage this exam.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["exam"] = self.exam
        context["questions"] = self.exam.questions.prefetch_related("choices").all()
        context["form"] = QuestionForm()
        context["publication_errors"] = self.exam.publication_errors
        context["has_attempts"] = self.exam.attempts.exists()
        return context


class ChoiceCreateView(TeacherRequiredMixin, CreateView):
    model = Choice
    form_class = ChoiceForm
    template_name = "exams/choice_form.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.question = get_object_or_404(
            Question.objects.select_related("exam"),
            pk=kwargs["question_pk"],
            exam__created_by=request.user,
        )
        if self.question.exam.attempts.exists():
            return HttpResponseForbidden("Exam content cannot be changed after a student starts an attempt.")
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        form.instance.question = self.question
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy("exam_detail", kwargs={"pk": self.question.exam_id})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["question"] = self.question
        return context


class ExamPublishView(TeacherRequiredMixin, View):
    """Publish an owned exam only after all questions are ready."""

    def post(self, request, *args, **kwargs):
        exam = get_object_or_404(Exam, pk=kwargs["pk"], created_by=request.user)
        if exam.is_published:
            messages.info(request, "This exam is already published.")
            return redirect("exam_detail", pk=exam.pk)

        errors = exam.publication_errors
        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            exam.is_published = True
            exam.save(update_fields=["is_published"])
            messages.success(request, "Exam published successfully. Students can now take it.")
        return redirect("exam_detail", pk=exam.pk)


class TakeExamView(LoginRequiredMixin, TemplateView):
    template_name = "exams/take_exam.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if request.user.is_staff:
            return HttpResponseForbidden("Teacher accounts cannot take student exams.")
        self.exam = get_object_or_404(Exam, pk=kwargs["pk"])
        if not self.exam.is_published or self.exam.publication_errors:
            raise Http404("This exam is not available.")
        return super().dispatch(request, *args, **kwargs)

    def _get_or_start_attempt(self):
        try:
            attempt, _ = ExamAttempt.objects.get_or_create(
                user=self.request.user,
                exam=self.exam,
                defaults={"duration_minutes": self.exam.duration_minutes},
            )
        except IntegrityError:
            attempt = ExamAttempt.objects.get(user=self.request.user, exam=self.exam)
        return attempt

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attempt = self._get_or_start_attempt()
        if attempt.is_completed:
            context["already_taken"] = True
            context["attempt"] = attempt
            return context
        remaining = max(0, int((attempt.deadline - timezone.now()).total_seconds()))
        if remaining == 0:
            attempt.completed_at = timezone.now()
            attempt.total_points = sum(self.exam.questions.values_list("points", flat=True))
            attempt.save(update_fields=["completed_at", "total_points"])
            context["already_taken"] = True
            context["attempt"] = attempt
            context["expired"] = True
            return context
        context["exam"] = self.exam
        context["attempt"] = attempt
        context["remaining_seconds"] = remaining
        context["questions"] = self.exam.questions.prefetch_related("choices").all()
        return context

    def post(self, request, *args, **kwargs):
        with transaction.atomic():
            attempt = get_object_or_404(
                ExamAttempt.objects.select_for_update(), user=request.user, exam=self.exam
            )
            if attempt.is_completed:
                return redirect("exam_result", pk=attempt.pk)
            if timezone.now() >= attempt.deadline:
                attempt.total_points = sum(self.exam.questions.values_list("points", flat=True))
                attempt.completed_at = timezone.now()
                attempt.save(update_fields=["total_points", "completed_at"])
                messages.error(request, "The exam time has expired. Late answers were not accepted.")
                return redirect("exam_result", pk=attempt.pk)

            questions = list(self.exam.questions.all())
            score = 0
            total_points = sum(question.points for question in questions)
            for question in questions:
                choice_id = request.POST.get(f"question_{question.pk}")
                if not choice_id:
                    continue
                choice = Choice.objects.filter(pk=choice_id, question=question).first()
                if choice is None:
                    continue
                answer, _ = StudentAnswer.objects.get_or_create(
                    attempt=attempt,
                    question=question,
                    defaults={"choice": choice},
                )
                if answer.choice.is_correct:
                    score += question.points

            attempt.score = score
            attempt.total_points = total_points
            attempt.completed_at = timezone.now()
            attempt.save(update_fields=["score", "total_points", "completed_at"])
        return redirect("exam_result", pk=attempt.pk)


class ExamResultView(LoginRequiredMixin, TemplateView):
    template_name = "exams/exam_result.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attempt = get_object_or_404(
            ExamAttempt.objects.filter(completed_at__isnull=False)
            .select_related("exam")
            .prefetch_related("answers__question", "answers__choice"),
            pk=self.kwargs["pk"],
            user=self.request.user,
        )
        answers_by_question = {
            answer.question_id: answer for answer in attempt.answers.all()
        }
        review = []
        for question in attempt.exam.questions.prefetch_related("choices").all():
            answer = answers_by_question.get(question.pk)
            correct_choice = question.choices.filter(is_correct=True).first()
            earned_points = question.points if answer and answer.choice.is_correct else 0
            review.append({
                "question": question,
                "answer": answer,
                "correct_choice": correct_choice,
                "earned_points": earned_points,
            })

        context["attempt"] = attempt
        context["percentage"] = (
            round((attempt.score / attempt.total_points) * 100, 1)
            if attempt.total_points else 0
        )
        context["review"] = review
        return context


class ExamReportView(TeacherRequiredMixin, TemplateView):
    template_name = "exams/exam_report.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        exam = get_object_or_404(Exam, pk=self.kwargs["pk"], created_by=self.request.user)
        attempts = list(
            ExamAttempt.objects.filter(exam=exam, completed_at__isnull=False)
            .select_related("user").order_by("-completed_at")
        )
        percentages = [
            attempt.score / attempt.total_points * 100
            for attempt in attempts if attempt.total_points
        ]
        pass_count = sum(value >= 50 for value in percentages)
        question_stats = []
        attempt_ids = [attempt.pk for attempt in attempts]
        for question in exam.questions.all():
            correct_count = StudentAnswer.objects.filter(
                attempt_id__in=attempt_ids,
                question=question,
                choice__is_correct=True,
            ).count()
            accuracy = round(correct_count / len(attempts) * 100, 1) if attempts else 0
            question_stats.append({
                "question": question,
                "correct_count": correct_count,
                "attempt_count": len(attempts),
                "accuracy": accuracy,
            })

        context.update({
            "exam": exam,
            "attempts": attempts,
            "total_attempts": len(attempts),
            "avg_score": round(sum(percentages) / len(percentages), 1) if percentages else 0,
            "pass_rate": round(pass_count / len(percentages) * 100, 1) if percentages else 0,
            "question_stats": question_stats,
        })
        return context
