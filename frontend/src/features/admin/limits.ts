/**
 * Used by server and client components. A server component that imports a constant from a
 * `"use client"` file gets a reference to it instead of its value, without any error.
 */

/** How many recent jobs the sources page shows. */
export const JOBS_LIMIT = 20;

/** How many learned answers or examples are on one page of the review. */
export const KNOWLEDGE_LIMIT = 20;

/** How many conversations are loaded at a time. */
export const CONVERSATIONS_LIMIT = 30;

/** How many of the last messages of a conversation are shown. */
export const MESSAGES_LIMIT = 100;

/** The period the insights page starts with. */
export const INSIGHTS_DAYS = 7;
