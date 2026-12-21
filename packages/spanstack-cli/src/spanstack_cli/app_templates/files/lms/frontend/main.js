// __APP_TITLE__ frontend — catalog, course player, quizzes, certificates.
// Built with Spanstack: @spanstack/client + auth + i18n via /shared.js.
import {
  api, auth, boot, esc, errorText, refreshBell, setNav, t, toast,
} from '/shared.js';

const app = document.getElementById('app');
const hero = `
  <h1>Learn something <span class="gradient-text">new</span></h1>
  <p class="muted">Browse the catalog, enroll, work through lessons at your
  own pace, pass the quiz and earn a verifiable certificate.</p>`;

let profile = null;
let showAuth = null;
let view = 'catalog'; // catalog | course | learning | instructor | verify
let currentCourseId = '';
let myLearning = { learning: [], certificates: [] };

function nav() {
  if (!profile) return; // boot() sets the guest Log in nav
  const items = [
    { id: 'catalog', label: 'Catalog' },
    { id: 'learning', label: 'My learning' },
    { id: 'verify', label: 'Verify certificate' },
  ];
  if (profile.role === 'instructor') items.push({ id: 'instructor', label: 'Instructor' });
  setNav(items, view === 'course' ? 'catalog' : view, (id) => {
    view = id;
    render().catch((e) => toast(errorText(e), true));
  });
}

async function refreshLearning() {
  if (!profile) { myLearning = { learning: [], certificates: [] }; return; }
  myLearning = await api.get('/api/my-learning');
}

function enrolledCourse(courseId) {
  return myLearning.learning.find((entry) => entry.id === courseId);
}

async function render() {
  nav();
  if (view === 'course' && currentCourseId) await renderCourse(currentCourseId);
  else if (view === 'learning' && profile) await renderLearning();
  else if (view === 'instructor' && profile?.role === 'instructor') await renderInstructor();
  else if (view === 'verify') renderVerify();
  else await renderCatalog();
}

// ---------------------------------------------------------------- catalog
async function renderCatalog() {
  await refreshLearning();
  const { courses } = await api.get('/api/courses');
  app.innerHTML = `
    <h2>Course catalog</h2>
    <div class="grid">
      ${courses.map((course) => {
        const mine = enrolledCourse(course.id);
        return `
        <article class="card">
          <div class="row spread"><strong>${esc(course.title)}</strong>
            <span class="badge">${esc(course.level)}</span></div>
          <p class="muted">${esc(course.description)}</p>
          <p class="muted" style="font-size:.85rem">
            ${esc(course.category)} · ${esc(course.lesson_count)} lessons ·
            ${esc(course.quiz_count)} quiz(zes) · ${esc(course.student_count)} students
            ${course.instructor_name ? `· by ${esc(course.instructor_name)}` : ''}</p>
          ${mine ? `
            <div class="progress"><div style="width:${esc(mine.progress.percent)}%"></div></div>
            <p class="muted">${esc(mine.progress.percent)}% complete</p>` : ''}
          <button class="btn btn-small" data-open-course="${esc(course.id)}">
            ${mine ? 'Continue course' : 'View course'}</button>
        </article>`;
      }).join('') || '<p class="muted">No courses yet. An instructor can create one.</p>'}
    </div>`;
  app.querySelectorAll('[data-open-course]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentCourseId = btn.dataset.openCourse;
      view = 'course';
      render().catch((e) => toast(errorText(e), true));
    });
  });
}

// ---------------------------------------------------------------- course page
async function renderCourse(courseId) {
  await refreshLearning();
  const { course } = await api.get(`/api/courses/${encodeURIComponent(courseId)}`);
  const mine = enrolledCourse(courseId);
  const completed = new Set(mine?.progress.completed_lesson_ids || []);
  app.innerHTML = `
    <button class="btn btn-ghost btn-small" id="back">← Catalog</button>
    <h2>${esc(course.title)}</h2>
    <p class="muted">${esc(course.description)}</p>
    <p><span class="badge">${esc(course.level)}</span>
       <span class="badge">${esc(course.category)}</span>
       ${course.instructor_name
         ? `<span class="muted">by ${esc(course.instructor_name)}</span>` : ''}</p>
    ${mine ? `
      <div class="progress"><div style="width:${esc(mine.progress.percent)}%"></div></div>
      <p class="muted">${esc(mine.progress.completed_lessons)} /
        ${esc(mine.progress.total_lessons)} lessons ·
        ${esc(mine.progress.percent)}% complete</p>`
      : `<button class="btn" id="enroll">${profile ? 'Enroll now' : 'Log in to enroll'}</button>`}
    <div id="lesson-reader"></div>
    ${course.modules.map((module) => `
      <section class="card">
        <h3>${esc(module.title)}</h3>
        ${module.lessons.map((lesson) => `
          <div class="row spread">
            <span>${completed.has(lesson.id) ? '✓ ' : ''}${esc(lesson.title)}
              ${lesson.free_preview ? '<span class="badge badge-ok">free preview</span>' : ''}
            </span>
            <button class="btn btn-ghost btn-small" data-lesson="${esc(lesson.id)}">
              ${mine || lesson.free_preview ? 'Read' : 'Locked'}</button>
          </div>`).join('')}
      </section>`).join('')}
    ${course.quizzes.map((quiz) => {
      const result = mine?.quizzes.find((q) => q.id === quiz.id);
      return `
      <section class="card">
        <div class="row spread"><strong>${esc(quiz.title)}</strong>
          ${result?.passed ? '<span class="badge badge-ok">passed</span>' : ''}</div>
        <p class="muted">${esc(quiz.question_count)} questions · pass at
          ${esc(quiz.passing_score)}%
          ${result?.best_score != null ? `· best ${esc(result.best_score)}%` : ''}
          ${result ? `· ${esc(result.attempts)} attempt(s)` : ''}</p>
        <button class="btn btn-small" data-quiz="${esc(quiz.id)}"
          ${mine ? '' : 'disabled'}>${mine ? 'Take quiz' : 'Enroll to take the quiz'}</button>
        <div id="quiz-box-${esc(quiz.id)}"></div>
      </section>`;
    }).join('')}
    <section class="card" id="certificate-box">
      <h3>Certificate</h3>
      <div id="certificate-body"><p class="muted">${esc(t('loading'))}</p></div>
    </section>`;

  document.getElementById('back').addEventListener('click', () => {
    view = 'catalog';
    render().catch((e) => toast(errorText(e), true));
  });
  document.getElementById('enroll')?.addEventListener('click', async () => {
    if (!profile) { showAuth?.(); return; }
    try {
      await api.post(`/api/courses/${encodeURIComponent(courseId)}/enroll`, {});
      toast('Enrolled. Happy learning!');
      refreshBell();
      await renderCourse(courseId);
    } catch (error) { toast(errorText(error), true); }
  });
  app.querySelectorAll('[data-lesson]').forEach((btn) => {
    btn.addEventListener('click', () => {
      readLesson(courseId, btn.dataset.lesson, Boolean(mine))
        .catch((e) => toast(errorText(e), true));
    });
  });
  app.querySelectorAll('[data-quiz]').forEach((btn) => {
    btn.addEventListener('click', () => {
      takeQuiz(courseId, btn.dataset.quiz).catch((e) => toast(errorText(e), true));
    });
  });
  await drawCertificate(courseId, mine);
}

async function drawCertificate(courseId, mine) {
  const box = document.getElementById('certificate-body');
  if (!box) return;
  const certificate = myLearning.certificates.find((c) => c.course_id === courseId);
  if (certificate) {
    box.innerHTML = `
      <p><strong>Certificate of Completion</strong></p>
      <p class="muted">${esc(certificate.student_name)} completed
        ${esc(certificate.course_title)} on
        ${esc(new Date(certificate.issued_at).toLocaleDateString())}.</p>
      <p>Verification code: <code>${esc(certificate.verification_code)}</code></p>`;
    return;
  }
  if (!mine) {
    box.innerHTML = '<p class="muted">Enroll, complete every lesson and pass '
      + 'the quiz to earn a certificate with a public verification code.</p>';
    return;
  }
  box.innerHTML = `
    <p class="muted">Complete every lesson and pass every quiz, then claim
      your certificate.</p>
    <button class="btn btn-small" id="claim-cert">Claim certificate</button>`;
  document.getElementById('claim-cert').addEventListener('click', async () => {
    try {
      const data = await api.post(
        `/api/courses/${encodeURIComponent(courseId)}/certificate`, {},
      );
      toast(`Certificate issued: ${data.certificate.verification_code}`);
      refreshBell();
      await renderCourse(courseId);
    } catch (error) { toast(errorText(error), true); }
  });
}

async function readLesson(courseId, lessonId, enrolled) {
  const reader = document.getElementById('lesson-reader');
  if (!profile) {
    // Guests can read free-preview text from the public course detail.
    const { course } = await api.get(`/api/courses/${encodeURIComponent(courseId)}`);
    const lesson = course.modules.flatMap((m) => m.lessons).find((l) => l.id === lessonId);
    if (!lesson?.content) { showAuth?.(); return; }
    reader.innerHTML = `
      <article class="card"><h3>${esc(lesson.title)}</h3>
        <p>${esc(lesson.content)}</p>
        <p class="muted">Free preview — log in and enroll for the full course.</p>
      </article>`;
    reader.scrollIntoView({ behavior: 'smooth' });
    return;
  }
  const data = await api.get(
    `/api/courses/${encodeURIComponent(courseId)}/lessons/${encodeURIComponent(lessonId)}`,
  );
  const { lesson } = data;
  reader.innerHTML = `
    <article class="card">
      <h3>${esc(lesson.title)}</h3>
      <p style="white-space:pre-wrap">${esc(lesson.content)}</p>
      ${enrolled ? `
        <button class="btn btn-small" id="toggle-complete">
          ${lesson.completed ? 'Mark as not completed' : 'Mark lesson complete'}</button>`
        : '<p class="muted">Free preview lesson.</p>'}
    </article>`;
  reader.scrollIntoView({ behavior: 'smooth' });
  document.getElementById('toggle-complete')?.addEventListener('click', async () => {
    try {
      const result = await api.post(
        `/api/courses/${encodeURIComponent(courseId)}/lessons/`
        + `${encodeURIComponent(lessonId)}/complete`,
        { completed: !lesson.completed },
      );
      toast(`Progress: ${result.progress.percent}%`);
      if (result.certificate) {
        toast(`Certificate issued: ${result.certificate.verification_code}`);
        refreshBell();
      }
      await renderCourse(courseId);
    } catch (error) { toast(errorText(error), true); }
  });
}

// ---------------------------------------------------------------- quiz
async function takeQuiz(courseId, quizId) {
  const box = document.getElementById(`quiz-box-${quizId}`);
  const { quiz } = await api.get(`/api/quizzes/${encodeURIComponent(quizId)}`);
  box.innerHTML = `
    <form id="quiz-form">
      ${quiz.questions.map((question, index) => `
        <fieldset class="card" style="border:1px solid var(--border)">
          <legend>${index + 1}. ${esc(question.prompt)}
            <span class="muted">(${esc(question.points)} pt)</span></legend>
          ${question.type === 'multiple_choice' ? question.choices.map((choice) => `
            <label style="display:block;margin:.35rem 0">
              <input type="radio" name="${esc(question.id)}" value="${esc(choice)}"
                style="width:auto" /> ${esc(choice)}</label>`).join('')
            : question.type === 'true_false' ? ['true', 'false'].map((value) => `
            <label style="display:block;margin:.35rem 0">
              <input type="radio" name="${esc(question.id)}" value="${value}"
                style="width:auto" /> ${value === 'true' ? 'True' : 'False'}</label>`).join('')
              : `<input name="${esc(question.id)}" placeholder="Your answer" />`}
        </fieldset>`).join('')}
      <button class="btn" type="submit">Submit quiz</button>
      <span class="muted">Pass at ${esc(quiz.passing_score)}%
        ${quiz.max_attempts ? `· ${esc(quiz.attempts_used)}/${esc(quiz.max_attempts)} attempts used` : ''}</span>
      <div id="quiz-result"></div>
    </form>`;
  box.scrollIntoView({ behavior: 'smooth' });
  document.getElementById('quiz-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const answers = {};
    for (const question of quiz.questions) {
      const value = form.get(question.id);
      if (value === null || value === '') continue;
      answers[question.id] = question.type === 'true_false' ? value === 'true' : value;
    }
    try {
      const data = await api.post(`/api/quizzes/${encodeURIComponent(quizId)}/submit`,
        { answers });
      const perQuestion = quiz.questions.map((question, index) => `
        <li>${index + 1}. ${data.attempt.per_question[question.id]
          ? '<span class="badge badge-ok">correct</span>'
          : '<span class="badge badge-danger">incorrect</span>'}
          ${esc(question.prompt)}</li>`).join('');
      document.getElementById('quiz-result').innerHTML = `
        <p><strong>${data.passed ? 'Passed 🎉' : 'Not passed yet'}</strong> —
          ${esc(data.score_percent)}% (attempt ${esc(data.attempt.attempt_number)})</p>
        <ul>${perQuestion}</ul>
        ${data.certificate
          ? `<p>Certificate issued: <code>${esc(data.certificate.verification_code)}</code></p>`
          : ''}`;
      if (data.certificate) refreshBell();
      await refreshLearning();
      drawCertificate(courseId, enrolledCourse(courseId)).catch(() => {});
    } catch (error) { toast(errorText(error), true); }
  });
}

// ---------------------------------------------------------------- my learning
async function renderLearning() {
  await refreshLearning();
  app.innerHTML = `
    <h2>My learning</h2>
    ${myLearning.learning.map((course) => `
      <article class="card">
        <div class="row spread"><strong>${esc(course.title)}</strong>
          <span class="badge">${esc(course.progress.percent)}%</span></div>
        <div class="progress"><div style="width:${esc(course.progress.percent)}%"></div></div>
        <p class="muted">${esc(course.progress.completed_lessons)} /
          ${esc(course.progress.total_lessons)} lessons
          ${course.quizzes.map((q) => `· ${esc(q.title)}: ${
            q.best_score == null ? 'not attempted' : `${esc(q.best_score)}%`
          }${q.passed ? ' (passed)' : ''}`).join('')}</p>
        <button class="btn btn-small" data-open-course="${esc(course.id)}">
          Continue</button>
      </article>`).join('')
      || '<p class="muted">You are not enrolled in any course yet.</p>'}
    <h3>My certificates</h3>
    ${myLearning.certificates.map((certificate) => `
      <article class="card">
        <strong>${esc(certificate.course_title)}</strong>
        <p class="muted">Issued ${esc(new Date(certificate.issued_at).toLocaleDateString())}
          · code <code>${esc(certificate.verification_code)}</code></p>
      </article>`).join('') || '<p class="muted">No certificates yet.</p>'}`;
  app.querySelectorAll('[data-open-course]').forEach((btn) => {
    btn.addEventListener('click', () => {
      currentCourseId = btn.dataset.openCourse;
      view = 'course';
      render().catch((e) => toast(errorText(e), true));
    });
  });
}

// ---------------------------------------------------------------- verify
function renderVerify() {
  app.innerHTML = `
    <h2>Verify a certificate</h2>
    <section class="card">
      <form id="verify-form">
        <label class="field"><span>Verification code</span>
          <input name="code" required placeholder="e.g. 9F2C…" /></label>
        <button class="btn" type="submit">Verify</button>
      </form>
      <div id="verify-result"></div>
    </section>`;
  document.getElementById('verify-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const code = new FormData(event.target).get('code').trim();
    const box = document.getElementById('verify-result');
    try {
      const data = await api.get(`/api/certificates/verify/${encodeURIComponent(code)}`);
      box.innerHTML = `
        <p><span class="badge badge-ok">valid</span></p>
        <p><strong>${esc(data.certificate.student_name)}</strong> completed
          <strong>${esc(data.certificate.course_title)}</strong> on
          ${esc(new Date(data.certificate.issued_at).toLocaleDateString())}.</p>`;
    } catch (error) {
      box.innerHTML = `<p><span class="badge badge-danger">not found</span>
        <span class="muted">${esc(errorText(error))}</span></p>`;
    }
  });
}

// ---------------------------------------------------------------- instructor
async function renderInstructor() {
  const [overview, studentsData] = await Promise.all([
    api.get('/api/instructor/overview'),
    api.get('/api/instructor/students'),
  ]);
  app.innerHTML = `
    <h2>Instructor</h2>
    <div class="grid">
      <article class="card"><div class="stat">${esc(overview.course_count)}</div>
        <p class="muted">Courses</p></article>
      <article class="card"><div class="stat">${esc(overview.enrollment_count)}</div>
        <p class="muted">Enrollments</p></article>
      <article class="card"><div class="stat">${esc(overview.attempt_count)}</div>
        <p class="muted">Quiz attempts</p></article>
      <article class="card"><div class="stat">${esc(overview.certificate_count)}</div>
        <p class="muted">Certificates</p></article>
    </div>
    <section class="card">
      <h3>Create a course</h3>
      <p class="muted">One module with lessons, plus an optional quiz.
        Use the API (see README) for multi-module courses.</p>
      <form id="course-form">
        <label class="field"><span>Course title</span>
          <input name="title" required /></label>
        <label class="field"><span>Description</span>
          <textarea name="description" rows="2"></textarea></label>
        <div class="row">
          <label class="field"><span>Level</span>
            <input name="level" value="Beginner" /></label>
          <label class="field"><span>Category</span>
            <input name="category" value="General" /></label>
          <label class="field"><span>Module title</span>
            <input name="module_title" value="Module 1" /></label>
        </div>
        <div id="lesson-fields"></div>
        <button class="btn btn-ghost btn-small" type="button" id="add-lesson">
          + Add lesson</button>
        <h4>Quiz (optional)</h4>
        <div class="row">
          <label class="field"><span>Quiz title</span>
            <input name="quiz_title" placeholder="Final Quiz" /></label>
          <label class="field"><span>Passing score %</span>
            <input name="passing_score" type="number" min="0" max="100" value="70" /></label>
        </div>
        <div id="question-fields"></div>
        <button class="btn btn-ghost btn-small" type="button" id="add-question">
          + Add question</button>
        <p><button class="btn" type="submit">Create course</button></p>
      </form>
    </section>
    <section class="card">
      <h3>Students &amp; progress</h3>
      ${studentsData.students.length ? `
      <table>
        <thead><tr><th>Student</th><th>Course</th><th>Progress</th>
          <th>Quiz</th><th>Certificate</th></tr></thead>
        <tbody>
        ${studentsData.students.map((student) => `
          <tr>
            <td>${esc(student.name)}<br /><span class="muted">${esc(student.email)}</span></td>
            <td>${esc(student.course_title)}</td>
            <td>${esc(student.progress.percent)}%
              (${esc(student.progress.completed_lessons)}/${esc(student.progress.total_lessons)})</td>
            <td>${student.quiz_results.map((q) => q.best_score == null
              ? '—' : `${esc(q.best_score)}%${q.passed ? ' ✓' : ''}`).join(', ') || '—'}</td>
            <td>${student.certificate
              ? `<code>${esc(student.certificate.verification_code)}</code>` : '—'}</td>
          </tr>`).join('')}
        </tbody>
      </table>` : '<p class="muted">No enrollments yet.</p>'}
    </section>`;

  const lessonFields = document.getElementById('lesson-fields');
  const addLesson = () => {
    const index = lessonFields.children.length;
    const wrap = document.createElement('div');
    wrap.className = 'card';
    wrap.innerHTML = `
      <label class="field"><span>Lesson ${index + 1} title</span>
        <input class="lesson-title" /></label>
      <label class="field"><span>Lesson content (text)</span>
        <textarea class="lesson-content" rows="3"></textarea></label>
      <label><input type="checkbox" class="lesson-preview" style="width:auto" />
        Free preview</label>`;
    lessonFields.appendChild(wrap);
  };
  addLesson();
  document.getElementById('add-lesson').addEventListener('click', addLesson);

  const questionFields = document.getElementById('question-fields');
  const addQuestion = () => {
    const index = questionFields.children.length;
    const wrap = document.createElement('div');
    wrap.className = 'card';
    wrap.innerHTML = `
      <label class="field"><span>Question ${index + 1}</span>
        <input class="q-prompt" /></label>
      <label class="field"><span>Type</span>
        <select class="q-type">
          <option value="multiple_choice">Multiple choice</option>
          <option value="true_false">True / false</option>
          <option value="short_answer">Short answer</option>
        </select></label>
      <label class="field"><span>Choices (multiple choice, one per line)</span>
        <textarea class="q-choices" rows="3"></textarea></label>
      <label class="field"><span>Correct answer
        (exact choice text, true/false, or accepted short answer)</span>
        <input class="q-answer" /></label>`;
    questionFields.appendChild(wrap);
  };
  document.getElementById('add-question').addEventListener('click', addQuestion);

  document.getElementById('course-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.target).entries());
    const lessons = [...lessonFields.children]
      .map((wrap) => ({
        title: wrap.querySelector('.lesson-title').value.trim(),
        content: wrap.querySelector('.lesson-content').value,
        free_preview: wrap.querySelector('.lesson-preview').checked,
      }))
      .filter((lesson) => lesson.title);
    const questions = [...questionFields.children]
      .map((wrap) => {
        const type = wrap.querySelector('.q-type').value;
        const rawAnswer = wrap.querySelector('.q-answer').value.trim();
        return {
          prompt: wrap.querySelector('.q-prompt').value.trim(),
          type,
          choices: wrap.querySelector('.q-choices').value
            .split('\n').map((c) => c.trim()).filter(Boolean),
          answer: type === 'true_false' ? rawAnswer.toLowerCase() === 'true' : rawAnswer,
        };
      })
      .filter((question) => question.prompt);
    const payload = {
      title: form.title,
      description: form.description,
      level: form.level,
      category: form.category,
      modules: [{ title: form.module_title || 'Module 1', lessons }],
    };
    if (questions.length) {
      payload.quiz = {
        title: form.quiz_title || 'Final Quiz',
        passing_score: Number(form.passing_score),
        questions,
      };
    }
    try {
      const data = await api.post('/api/instructor/courses', payload);
      toast(`Course created: ${data.course.title}`);
      currentCourseId = data.course.id;
      view = 'course';
      await render();
    } catch (error) { toast(errorText(error), true); }
  });
}

boot({
  hero,
  render: async (signedIn) => {
    profile = signedIn;
    view = 'catalog';
    await render();
  },
  renderGuest: async (openAuth) => {
    profile = null;
    showAuth = openAuth;
    view = 'catalog';
    await renderCatalog();
  },
}).catch((error) => toast(errorText(error), true));

// `auth` is wired by boot(); referenced here so linters keep the import.
void auth;
