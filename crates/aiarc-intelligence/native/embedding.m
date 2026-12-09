#import <Foundation/Foundation.h>
#import <NaturalLanguage/NaturalLanguage.h>
#include <stdint.h>
#include <string.h>

// Only access model assets already available from macOS. Never request an asset download.
void *ia_embedding_open(uint32_t kind, uint32_t *revision, uint32_t *dimension) {
    @autoreleasepool {
        @try {
            NLLanguage language = kind == 2 ? NLLanguageJapanese : NLLanguageEnglish;
            NLEmbedding *model = kind == 0 ? [NLEmbedding wordEmbeddingForLanguage:language]
                                           : [NLEmbedding sentenceEmbeddingForLanguage:language];
            if (!model || model.dimension == 0 || model.dimension > 2048 || model.revision > UINT32_MAX)
                return NULL;
            *revision = (uint32_t)model.revision;
            *dimension = (uint32_t)model.dimension;
            return (__bridge_retained void *)model;
        } @catch (NSException *exception) {
            return NULL;
        }
    }
}

void ia_embedding_close(void *handle) {
    @autoreleasepool {
        NLEmbedding *owner = (__bridge_transfer NLEmbedding *)handle;
        (void)owner;
    }
}

// The caller serializes access to this model and provides exactly dimension floats.
bool ia_embedding_encode(void *handle, uint32_t kind, const uint8_t *utf8, size_t length,
                         float *out, uint32_t dimension) {
    @autoreleasepool {
        @try {
            NLEmbedding *model = (__bridge NLEmbedding *)handle;
            if (model.dimension != dimension || dimension == 0 || dimension > 2048 || length > 65536)
                return false;
            NSString *text = [[NSString alloc] initWithBytes:utf8 length:length encoding:NSUTF8StringEncoding];
            if (!text || !text.length) return false;
            if (kind != 0) return [model getVector:out forString:text];
            NLTokenizer *tokenizer = [[NLTokenizer alloc] initWithUnit:NLTokenUnitWord];
            tokenizer.string = [text lowercaseStringWithLocale:[NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"]];
            [tokenizer setLanguage:NLLanguageEnglish];
            __block NSUInteger visited = 0;
            __block NSUInteger known = 0;
            [tokenizer enumerateTokensInRange:NSMakeRange(0, tokenizer.string.length)
                                   usingBlock:^(NSRange range, NLTokenizerAttributes flags, BOOL *stop) {
                (void)flags;
                float word[2048];
                if ([model getVector:word forString:[tokenizer.string substringWithRange:range]]) {
                    for (uint32_t i = 0; i < dimension; i++) out[i] += word[i];
                    known++;
                }
                if (++visited >= 128) *stop = YES;
            }];
            return known != 0;
        } @catch (NSException *exception) {
            return false;
        }
    }
}
