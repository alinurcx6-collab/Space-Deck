-- Таблица карточек для интервального повторения
CREATE TABLE IF NOT EXISTS public.flashcards (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id bigint NOT NULL,
    front text NOT NULL,
    back text NOT NULL,
    hint text NOT NULL DEFAULT '',
    box_level integer NOT NULL DEFAULT 1 CHECK (box_level >= 1),
    next_review_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Индекс по user_id (для статистики и общих выборок пользователя)
CREATE INDEX IF NOT EXISTS idx_flashcards_user_id
    ON public.flashcards (user_id);

-- Составной индекс для быстрого поиска следующей карточки на повторение (next_review_at <= now())
CREATE INDEX IF NOT EXISTS idx_flashcards_user_next_review
    ON public.flashcards (user_id, next_review_at);

-- Включаем Row-Level Security для защиты таблицы через Data API
-- (серверный Python-бот использует service_role / secret key и работает в обход RLS,
--  а публичные роли anon / authenticated не имеют доступа к чужим карточкам)
ALTER TABLE public.flashcards ENABLE ROW LEVEL SECURITY;