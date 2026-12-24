/* The part of string.h the small runtime in soft.c has. */
#pragma once
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
void *memcpy(void *__restrict, const void *__restrict, size_t);
void *memmove(void *, const void *, size_t);
void *memset(void *, int, size_t);
int memcmp(const void *, const void *, size_t);
size_t strlen(const char *);
int strcmp(const char *, const char *), strncmp(const char *, const char *, size_t);
char *strcpy(char *__restrict, const char *__restrict), *strncpy(char *__restrict, const char *__restrict, size_t), *strcat(char *__restrict, const char *__restrict);
#ifndef __cplusplus
char *strchr(const char *, int);
void *memchr(const void *, int, size_t);
#endif
#ifdef __cplusplus
}
#endif
