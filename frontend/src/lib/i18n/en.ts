export const en = {
  app: {
    name: "KB Chatbot",
    description: "Answers about products, orders and policies, with sources.",
  },
  common: {
    close: "Close",
    notifications: "Notifications",
    language: "Language",
    failed: "Something went wrong.",
    tryAgain: "Try again",
  },
  auth: {
    title: "Log in",
    intro: "Log in with the e-mail address and password you were given.",
    email: "E-mail",
    password: "Password",
    submit: "Log in",
    submitting: "Logging in…",
    errors: {
      wrong: "The e-mail address or password is not correct.",
      rateLimited: (seconds: number) => {
        const minutes = Math.ceil(seconds / 60);
        const wait =
          seconds < 60
            ? `${seconds} ${seconds === 1 ? "second" : "seconds"}`
            : `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
        return `Too many wrong attempts. Please try again in ${wait}.`;
      },
      unavailable: "The server is not answering right now. Please try again in a moment.",
      offline: "The server cannot be reached. Check your connection and try again.",
      generic: "Something went wrong. Please try again.",
    },
    signedInAs: (email: string) => `Logged in as ${email}`,
    logOut: "Log out",
    logOutFailed: "Logging out did not work. Please try again.",
  },
  admin: {
    title: "Admin panel",
    empty: "The tools for admins will appear here.",
    needsAdmin: "This page needs an admin login.",
    toChat: "Go to the chat",
  },
  chat: {
    title: "Chat",
    newChat: "New chat",
    skipToQuestion: "Skip to the question box",
    widget: {
      close: "Close the chat",
      starting: "Starting the chat…",
      unavailable: "This chat is not available on this site.",
      failed: "The chat could not be started.",
      // Without shop data the widget answers from documents only: no questions about orders.
      examples: [
        "How can I cancel my order?",
        "Which payment methods can I use?",
        "How do I ask for a refund?",
      ],
    },
    history: {
      title: "Conversations",
      open: "Show conversations",
      loading: "Loading conversations…",
      empty: "No conversations yet.",
      failed: "The conversations could not be loaded.",
      more: "Show older",
      untitled: "Untitled conversation",
    },
    loadingConversation: "Loading the conversation…",
    loadFailed: "The conversation could not be loaded.",
    olderHidden: "Older messages of this conversation are not shown.",
    emptyTitle: "How can I help?",
    emptyHint: "Ask about products, orders, delivery or returns.",
    examples: [
      "How can I cancel my order?",
      "How many orders were delivered last month?",
      "Which payment methods can I use?",
    ],
    you: "You",
    assistant: "Assistant",
    inputLabel: "Your question",
    placeholder: "Ask a question…",
    inputHint: "Enter sends, Shift+Enter starts a new line.",
    send: "Send",
    stop: "Stop",
    retry: "Try again",
    thinking: "Looking for the answer…",
    stopped: "Stopped before the end.",
    sources: "Sources",
    sourceLabel: (index: number, title: string) => `Source ${index}: ${title}`,
    sql: {
      summary: "SQL used",
      rows: (count: number) => (count === 1 ? "1 row" : `${count} rows`),
      truncated: (count: number) => `The query found more rows; the first ${count} are shown.`,
      noRows: "The query found no rows.",
      notKept: "The rows of earlier answers are not kept. Ask again to see them.",
    },
    feedback: {
      label: "Rate this answer",
      up: "Helpful",
      down: "Not helpful",
      addComment: "Add a comment",
      commentLabel: "Comment (optional)",
      send: "Send",
      thanks: "Thank you for your feedback.",
      failed: "Your rating could not be saved. Please try again.",
    },
    passage: {
      loading: "Loading the passage…",
      changed: "This passage has changed since the answer was written. The answer used this part:",
      failed: "The passage could not be loaded. The answer used this part:",
    },
    errors: {
      rateLimited: "Too many questions at once. Please wait a moment and try again.",
      unavailable: "The assistant is not available right now. Please try again in a moment.",
      offline: "The server cannot be reached. Check your connection and try again.",
      brokenOff: "The connection broke off before the answer was complete.",
      notFound: "This conversation no longer exists. Please start a new chat.",
      incomplete: "This answer was not completed.",
      generic: "Something went wrong. Please try again.",
    },
  },
};
