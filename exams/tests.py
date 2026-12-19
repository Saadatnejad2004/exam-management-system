from datetime import timedelta

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction, connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .forms import ExamForm
from .models import Choice, Exam, ExamAttempt, Question, StudentAnswer


class ExamSecurityAndTimingTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(username="teacher", password="StrongPass123!", is_staff=True)
        self.other_teacher = User.objects.create_user(username="other", password="StrongPass123!", is_staff=True)
        self.student = User.objects.create_user(username="student", password="StrongPass123!")
        self.exam = Exam.objects.create(title="Physics", duration_minutes=30, created_by=self.teacher, is_published=True)
        self.question = Question.objects.create(exam=self.exam, text="2 + 2?", points=2)
        self.correct = Choice.objects.create(question=self.question, text="4", is_correct=True)
        self.wrong = Choice.objects.create(question=self.question, text="5", is_correct=False)

    def test_public_registration_cannot_create_teacher(self):
        response = self.client.post(reverse("register"), {
            "username": "newstudent", "email": "student@example.com",
            "password1": "SafePass123!", "password2": "SafePass123!", "is_teacher": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.get(username="newstudent").is_staff)

    def test_teacher_cannot_manage_another_teachers_exam(self):
        self.client.login(username="other", password="StrongPass123!")
        self.assertEqual(self.client.get(reverse("exam_detail", args=[self.exam.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("question_create", args=[self.exam.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("choice_create", args=[self.question.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("exam_report", args=[self.exam.pk])).status_code, 404)

    def test_student_cannot_open_teacher_management_page(self):
        self.client.login(username="student", password="StrongPass123!")
        self.assertEqual(self.client.get(reverse("exam_detail", args=[self.exam.pk])).status_code, 403)

    def test_teacher_cannot_take_exam_as_a_student(self):
        self.client.login(username="teacher", password="StrongPass123!")
        self.assertEqual(self.client.get(reverse("take_exam", args=[self.exam.pk])).status_code, 403)

    def test_exam_duration_must_be_at_least_one_minute(self):
        form = ExamForm(data={"title": "Invalid duration", "description": "", "duration_minutes": 0})
        self.assertFalse(form.is_valid())
        self.assertIn("duration_minutes", form.errors)

    def test_attempt_is_created_once_and_timer_survives_refresh(self):
        self.client.login(username="student", password="StrongPass123!")
        url = reverse("take_exam", args=[self.exam.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        original_start = attempt.started_at
        self.client.get(url)
        attempt.refresh_from_db()
        self.assertEqual(attempt.started_at, original_start)

    def test_active_attempt_keeps_original_exam_duration(self):
        self.client.login(username="student", password="StrongPass123!")
        url = reverse("take_exam", args=[self.exam.pk])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        original_deadline = attempt.deadline
        self.assertEqual(attempt.duration_minutes, 30)

        # Editing the exam later must not extend or shorten an active attempt.
        self.exam.duration_minutes = 90
        self.exam.save(update_fields=["duration_minutes"])

        attempt.refresh_from_db()
        self.assertEqual(attempt.duration_minutes, 30)
        self.assertEqual(attempt.deadline, original_deadline)

    def test_submission_is_graded_and_locked_after_completion(self):
        self.client.login(username="student", password="StrongPass123!")
        url = reverse("take_exam", args=[self.exam.pk])
        self.client.get(url)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        response = self.client.post(url, {f"question_{self.question.pk}": str(self.correct.pk)})
        self.assertRedirects(response, reverse("exam_result", args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, 2)
        self.assertIsNotNone(attempt.completed_at)
        self.assertEqual(attempt.answers.count(), 1)
        self.assertRedirects(self.client.post(url, {}), reverse("exam_result", args=[attempt.pk]))

    def test_expired_attempt_rejects_late_answers(self):
        self.client.login(username="student", password="StrongPass123!")
        url = reverse("take_exam", args=[self.exam.pk])
        self.client.get(url)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        attempt.started_at = timezone.now() - timedelta(minutes=31)
        attempt.save(update_fields=["started_at"])
        response = self.client.post(url, {f"question_{self.question.pk}": str(self.correct.pk)})
        self.assertRedirects(response, reverse("exam_result", args=[attempt.pk]))
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, 0)
        self.assertEqual(attempt.answers.count(), 0)
        self.assertIsNotNone(attempt.completed_at)

    def test_invalid_choice_from_another_question_is_ignored(self):
        another_question = Question.objects.create(exam=self.exam, text="Other?", points=1)
        another_choice = Choice.objects.create(
            question=another_question,
            text="Other answer",
            is_correct=True,
        )
        Choice.objects.create(
            question=another_question,
            text="Another answer",
            is_correct=False,
        )

        self.client.login(username="student", password="StrongPass123!")
        url = reverse("take_exam", args=[self.exam.pk])
        self.client.get(url)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)

        self.client.post(url, {f"question_{self.question.pk}": str(another_choice.pk)})
        self.assertFalse(StudentAnswer.objects.filter(attempt=attempt).exists())

    def test_answer_uniqueness_constraint(self):
        attempt = ExamAttempt.objects.create(
            user=self.student,
            exam=self.exam,
            duration_minutes=self.exam.duration_minutes,
        )
        StudentAnswer.objects.create(attempt=attempt, question=self.question, choice=self.correct)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StudentAnswer.objects.create(attempt=attempt, question=self.question, choice=self.correct)

    def test_student_cannot_take_unpublished_exam(self):
        draft = Exam.objects.create(title="Draft", created_by=self.teacher)
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.get(reverse("take_exam", args=[draft.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ExamAttempt.objects.filter(user=self.student, exam=draft).exists())

    def test_student_dashboard_only_shows_published_exams(self):
        draft = Exam.objects.create(title="Draft", created_by=self.teacher)
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, self.exam.title)
        self.assertNotContains(response, draft.title)

    def test_teacher_can_publish_ready_exam(self):
        draft = Exam.objects.create(title="Ready draft", created_by=self.teacher)
        question = Question.objects.create(exam=draft, text="Ready?", points=1)
        Choice.objects.create(question=question, text="Yes", is_correct=True)
        Choice.objects.create(question=question, text="No", is_correct=False)
        self.client.login(username="teacher", password="StrongPass123!")
        response = self.client.post(reverse("exam_publish", args=[draft.pk]))
        self.assertRedirects(response, reverse("exam_detail", args=[draft.pk]))
        draft.refresh_from_db()
        self.assertTrue(draft.is_published)

    def test_teacher_cannot_publish_exam_with_incomplete_questions(self):
        draft = Exam.objects.create(title="Incomplete draft", created_by=self.teacher)
        question = Question.objects.create(exam=draft, text="Incomplete?", points=1)
        Choice.objects.create(question=question, text="Only choice", is_correct=True)
        self.client.login(username="teacher", password="StrongPass123!")
        self.client.post(reverse("exam_publish", args=[draft.pk]))
        draft.refresh_from_db()
        self.assertFalse(draft.is_published)

    def test_exam_content_cannot_be_extended_after_attempt_starts(self):
        self.client.login(username="student", password="StrongPass123!")
        self.client.get(reverse("take_exam", args=[self.exam.pk]))
        self.client.logout()
        self.client.login(username="teacher", password="StrongPass123!")
        question_response = self.client.post(reverse("question_create", args=[self.exam.pk]), {
            "text": "Late question", "points": 1,
        })
        choice_response = self.client.post(reverse("choice_create", args=[self.question.pk]), {
            "text": "Late choice", "is_correct": "on",
        })
        self.assertEqual(question_response.status_code, 403)
        self.assertEqual(choice_response.status_code, 403)

    def test_in_progress_attempt_result_is_not_accessible(self):
        self.client.login(username="student", password="StrongPass123!")
        self.client.get(reverse("take_exam", args=[self.exam.pk]))
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        response = self.client.get(reverse("exam_result", args=[attempt.pk]))
        self.assertEqual(response.status_code, 404)

    def test_completed_result_shows_answer_review(self):
        self.client.login(username="student", password="StrongPass123!")
        take_url = reverse("take_exam", args=[self.exam.pk])
        self.client.get(take_url)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        self.client.post(take_url, {f"question_{self.question.pk}": str(self.correct.pk)})
        response = self.client.get(reverse("exam_result", args=[attempt.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Answer Review")
        self.assertContains(response, "Your answer:")
        self.assertContains(response, "Correct answer:")
        self.assertContains(response, "4")

    def test_result_review_prefetches_choices_without_n_plus_one_queries(self):
        questions = [self.question]

        for index in range(4):
            question = Question.objects.create(
                exam=self.exam,
                text=f"Additional question {index}",
                points=1,
            )
            Choice.objects.create(
                question=question,
                text=f"Correct option {index}",
                is_correct=True,
            )
            Choice.objects.create(
                question=question,
                text=f"Wrong option {index}",
                is_correct=False,
            )
            questions.append(question)

        attempt = ExamAttempt.objects.create(
            user=self.student,
            exam=self.exam,
            duration_minutes=self.exam.duration_minutes,
            score=2,
            total_points=sum(question.points for question in questions),
            completed_at=timezone.now(),
        )

        StudentAnswer.objects.create(
            attempt=attempt,
            question=self.question,
            choice=self.correct,
        )

        self.client.login(username="student", password="StrongPass123!")

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(
                reverse("exam_result", args=[attempt.pk])
            )

        self.assertEqual(response.status_code, 200)

        choice_queries = [
            query["sql"]
            for query in captured.captured_queries
            if 'FROM "exams_choice"' in query["sql"]
        ]

        self.assertEqual(len(choice_queries), 1)

        self.assertEqual(len(choice_queries), 1)

        self.assertEqual(len(response.context["review"]), 5)
        self.assertTrue(
            all(item["correct_choice"] for item in response.context["review"])
        )

    def test_student_dashboard_shows_attempt_history(self):
        self.client.login(username="student", password="StrongPass123!")
        take_url = reverse("take_exam", args=[self.exam.pk])
        self.client.get(take_url)
        attempt = ExamAttempt.objects.get(user=self.student, exam=self.exam)
        self.client.post(take_url, {f"question_{self.question.pk}": str(self.correct.pk)})
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "My Attempt History")
        self.assertContains(response, "View result")
        self.assertContains(response, reverse("exam_result", args=[attempt.pk]))

    def test_teacher_report_includes_pass_rate_and_question_accuracy(self):
        attempt = ExamAttempt.objects.create(
            user=self.student, exam=self.exam,
            duration_minutes=self.exam.duration_minutes,
            score=2, total_points=2, completed_at=timezone.now(),
        )
        StudentAnswer.objects.create(attempt=attempt, question=self.question, choice=self.correct)
        self.client.login(username="teacher", password="StrongPass123!")
        response = self.client.get(reverse("exam_report", args=[self.exam.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total_attempts"], 1)
        self.assertEqual(response.context["avg_score"], 100)
        self.assertEqual(response.context["pass_rate"], 100)
        self.assertEqual(response.context["question_stats"][0]["accuracy"], 100)



    def test_profile_page_updates_only_the_logged_in_user(self):
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.post(reverse("profile"), {
            "first_name": "Alex",
            "last_name": "Student",
            "email": "alex@example.com",
        })
        self.assertRedirects(response, reverse("profile"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, "Alex")
        self.assertEqual(self.student.email, "alex@example.com")

    def test_profile_requires_authentication(self):
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_password_change_uses_current_password_and_keeps_session(self):
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.post(reverse("password_change"), {
            "old_password": "StrongPass123!",
            "new_password1": "NewSafePass456!",
            "new_password2": "NewSafePass456!",
        })
        self.assertRedirects(response, reverse("password_change_done"))
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password("NewSafePass456!"))
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        dashboard_response = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard_response.status_code, 200)

    def test_student_search_never_exposes_drafts(self):
        draft = Exam.objects.create(title="Secret Draft Physics", created_by=self.teacher)
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.get(reverse("dashboard"), {"q": "Physics", "status": "draft"})
        self.assertContains(response, self.exam.title)
        self.assertNotContains(response, draft.title)

    def test_teacher_can_filter_owned_exams_by_publication_status(self):
        draft = Exam.objects.create(title="Teacher Draft", created_by=self.teacher)
        self.client.login(username="teacher", password="StrongPass123!")
        response = self.client.get(reverse("dashboard"), {"status": "draft"})
        self.assertContains(response, draft.title)
        self.assertNotContains(response, self.exam.title)

    def test_dashboard_exam_list_is_paginated(self):
        for index in range(7):
            Exam.objects.create(
                title=f"Additional exam {index}",
                created_by=self.teacher,
                is_published=True,
            )
        self.client.login(username="student", password="StrongPass123!")
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["exam_page"].paginator.per_page, 6)
        self.assertEqual(response.context["exam_page"].paginator.num_pages, 2)
