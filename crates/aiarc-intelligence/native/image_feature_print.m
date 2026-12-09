#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <Vision/Vision.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum {
    image_success = 0,
    image_invalid = 1,
    image_limit = 2,
    image_vision_unavailable = 3,
    input_bytes_maximum = 4 * 1024 * 1024,
    input_edge_maximum = 2048,
    thumbnail_edge_maximum = 512,
    feature_elements_maximum = 2048,
    classification_count_maximum = 8,
    classification_label_bytes = 256,
};

static bool has_png_animation(NSDictionary *properties) {
    NSDictionary *png = properties[(__bridge NSString *)kCGImagePropertyPNGDictionary];
    return [png isKindOfClass:[NSDictionary class]] &&
           (png[(__bridge NSString *)kCGImagePropertyAPNGLoopCount] != nil ||
            png[(__bridge NSString *)kCGImagePropertyAPNGFrameInfoArray] != nil ||
            png[(__bridge NSString *)kCGImagePropertyAPNGDelayTime] != nil);
}

// ImageIO can render a partial image without reporting an incomplete frame.
// For this probe the file must end at its format's required terminator.
static bool complete_image_bytes(const uint8_t *bytes, size_t length, bool png) {
    static const uint8_t png_end[] = {0, 0, 0, 0, 'I', 'E', 'N', 'D', 0xae, 0x42, 0x60, 0x82};
    static const uint8_t jpeg_end[] = {0xff, 0xd9};
    const uint8_t *end = png ? png_end : jpeg_end;
    size_t end_size = png ? sizeof(png_end) : sizeof(jpeg_end);
    return length >= end_size && memcmp(bytes + length - end_size, end, end_size) == 0;
}

// The caller owns the returned thumbnail on success.
static int32_t create_bounded_thumbnail(const uint8_t *bytes, size_t length,
                                        CGImageRef *out) {
    if (!bytes || length == 0)
        return image_invalid;
    if (length > input_bytes_maximum)
        return image_limit;

    @autoreleasepool {
        CGImageSourceRef source = NULL;
        CGImageRef thumbnail = NULL;
        @try {
            NSData *data = [NSData dataWithBytes:bytes length:length];
            NSDictionary *metadataOptions = @{(__bridge NSString *)kCGImageSourceShouldCache : @NO};
            source = CGImageSourceCreateWithData((__bridge CFDataRef)data,
                                                  (__bridge CFDictionaryRef)metadataOptions);
            if (!source)
                return image_invalid;
            CFStringRef type = CGImageSourceGetType(source);
            if (!type)
                return image_invalid;
            bool png = CFEqual(type, CFSTR("public.png"));
            if ((!png && !CFEqual(type, CFSTR("public.jpeg"))) ||
                !complete_image_bytes(bytes, length, png) ||
                CGImageSourceGetStatus(source) != kCGImageStatusComplete ||
                CGImageSourceGetCount(source) != 1 ||
                CGImageSourceGetStatusAtIndex(source, 0) != kCGImageStatusComplete)
                return image_invalid;

            NSDictionary *properties = CFBridgingRelease(
                CGImageSourceCopyPropertiesAtIndex(source, 0, (__bridge CFDictionaryRef)metadataOptions));
            if (png) {
                NSDictionary *container = CFBridgingRelease(
                    CGImageSourceCopyProperties(source, (__bridge CFDictionaryRef)metadataOptions));
                if (has_png_animation(container) || has_png_animation(properties))
                    return image_invalid;
            }
            NSNumber *widthValue = properties[(__bridge NSString *)kCGImagePropertyPixelWidth];
            NSNumber *heightValue = properties[(__bridge NSString *)kCGImagePropertyPixelHeight];
            if (![widthValue isKindOfClass:[NSNumber class]] ||
                ![heightValue isKindOfClass:[NSNumber class]])
                return image_invalid;
            double width = widthValue.doubleValue;
            double height = heightValue.doubleValue;
            if (!isfinite(width) || !isfinite(height) || width < 1 || height < 1 ||
                floor(width) != width || floor(height) != height)
                return image_invalid;
            if (width > input_edge_maximum || height > input_edge_maximum)
                return image_limit;

            // Always derive the downsampled image from checked original pixels,
            // applying EXIF orientation rather than trusting an embedded preview.
            NSDictionary *thumbnailOptions = @{
                (__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways : @YES,
                (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform : @YES,
                (__bridge NSString *)kCGImageSourceShouldCacheImmediately : @YES,
                (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize : @(thumbnail_edge_maximum),
            };
            thumbnail = CGImageSourceCreateThumbnailAtIndex(
                source, 0, (__bridge CFDictionaryRef)thumbnailOptions);
            if (!thumbnail || CGImageGetWidth(thumbnail) > thumbnail_edge_maximum ||
                CGImageGetHeight(thumbnail) > thumbnail_edge_maximum)
                return image_invalid;

            *out = thumbnail;
            thumbnail = NULL;
            return image_success;
        } @finally {
            if (thumbnail)
                CGImageRelease(thumbnail);
            if (source)
                CFRelease(source);
        }
    }
}

// Shared by the still-image and video probes. The caller owns the source image
// and consumes the retained observation only on success.
int32_t ia_probe_image_feature_from_cgimage(CGImageRef image, void **out, uint32_t *elements) {
    if (out)
        *out = NULL;
    if (elements)
        *elements = 0;
    if (!image || !out || !elements)
        return image_invalid;

    @autoreleasepool {
        @try {
            if (@available(macOS 14.0, *)) {
                NSUInteger revision = VNGenerateImageFeaturePrintRequestRevision2;
                if (![VNGenerateImageFeaturePrintRequest.supportedRevisions containsIndex:revision])
                    return image_vision_unavailable;
                VNGenerateImageFeaturePrintRequest *request = [[VNGenerateImageFeaturePrintRequest alloc] init];
                request.revision = revision;
                request.imageCropAndScaleOption = VNImageCropAndScaleOptionScaleFit;
                VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:image
                                                                                     options:@{}];
                if (![handler performRequests:@[request] error:NULL])
                    return image_vision_unavailable;
                VNFeaturePrintObservation *feature = request.results.firstObject;
                NSUInteger count = feature.elementCount;
                if (!feature || feature.requestRevision != revision || feature.elementType != VNElementTypeFloat ||
                    count == 0 || count > feature_elements_maximum)
                    return image_vision_unavailable;
                *out = (__bridge_retained void *)feature;
                *elements = (uint32_t)count;
                return image_success;
            }
            return image_vision_unavailable;
        } @catch (NSException *exception) {
            (void)exception;
            return image_vision_unavailable;
        }
    }
}

// The caller keeps the compressed bytes valid during the call and owns the
// returned observation on success. Image data never leaves this process.
int32_t ia_probe_image_feature(const uint8_t *bytes, size_t length, void **out,
                               uint32_t *elements) {
    if (out)
        *out = NULL;
    if (elements)
        *elements = 0;
    if (!out || !elements)
        return image_invalid;

    @autoreleasepool {
        CGImageRef thumbnail = NULL;
        @try {
            int32_t status = create_bounded_thumbnail(bytes, length, &thumbnail);
            if (status != image_success)
                return status;
            return ia_probe_image_feature_from_cgimage(thumbnail, out, elements);
        } @catch (NSException *exception) {
            (void)exception;
            return image_vision_unavailable;
        } @finally {
            if (thumbnail)
                CGImageRelease(thumbnail);
        }
    }
}

// Labels occupy 8 slots of 256 bytes each. Each populated slot contains a
// NUL-terminated UTF-8 identifier, paired with its confidence by index.
int32_t ia_probe_image_classify(const uint8_t *bytes, size_t length, uint8_t *labels,
                               float *confidences, uint32_t *count) {
    if (labels)
        memset(labels, 0, classification_count_maximum * classification_label_bytes);
    if (confidences)
        memset(confidences, 0, classification_count_maximum * sizeof(*confidences));
    if (count)
        *count = 0;
    if (!labels || !confidences || !count)
        return image_invalid;

    @autoreleasepool {
        CGImageRef thumbnail = NULL;
        @try {
            int32_t status = create_bounded_thumbnail(bytes, length, &thumbnail);
            if (status != image_success)
                return status;

            if (@available(macOS 14.0, *)) {
                NSUInteger revision = VNClassifyImageRequestRevision2;
                if (![VNClassifyImageRequest.supportedRevisions containsIndex:revision])
                    return image_vision_unavailable;

                VNClassifyImageRequest *request = [[VNClassifyImageRequest alloc] init];
                request.revision = revision;
                VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithCGImage:thumbnail
                                                                                     options:@{}];
                if (![handler performRequests:@[request] error:NULL])
                    return image_vision_unavailable;

                NSMutableArray<VNClassificationObservation *> *ranked = [NSMutableArray array];
                for (VNClassificationObservation *observation in request.results) {
                    float confidence = observation.confidence;
                    if (observation.requestRevision == revision && isfinite(confidence) &&
                        confidence >= 0.0f && confidence <= 1.0f)
                        [ranked addObject:observation];
                }
                [ranked sortUsingComparator:^NSComparisonResult(VNClassificationObservation *left,
                                                                VNClassificationObservation *right) {
                    if (left.confidence != right.confidence)
                        return left.confidence > right.confidence ? NSOrderedAscending : NSOrderedDescending;
                    return [left.identifier compare:right.identifier options:NSLiteralSearch];
                }];

                uint8_t ranked_labels[classification_count_maximum][classification_label_bytes] = {0};
                float ranked_confidences[classification_count_maximum] = {0};
                uint32_t used = 0;
                for (VNClassificationObservation *observation in ranked) {
                    NSData *identifier = [observation.identifier dataUsingEncoding:NSUTF8StringEncoding];
                    if (!identifier.length || identifier.length >= classification_label_bytes ||
                        memchr(identifier.bytes, '\0', identifier.length))
                        continue;
                    memcpy(ranked_labels[used], identifier.bytes, identifier.length);
                    ranked_confidences[used] = observation.confidence;
                    if (++used == classification_count_maximum)
                        break;
                }
                memcpy(labels, ranked_labels, sizeof(ranked_labels));
                memcpy(confidences, ranked_confidences, sizeof(ranked_confidences));
                *count = used;
                return image_success;
            }
            return image_vision_unavailable;
        } @catch (NSException *exception) {
            (void)exception;
            return image_vision_unavailable;
        } @finally {
            if (thumbnail)
                CGImageRelease(thumbnail);
        }
    }
}

bool ia_probe_image_distance(void *left, void *right, float *out) {
    if (!left || !right || !out)
        return false;
    *out = 0;
    @autoreleasepool {
        @try {
            VNFeaturePrintObservation *first = (__bridge VNFeaturePrintObservation *)left;
            VNFeaturePrintObservation *second = (__bridge VNFeaturePrintObservation *)right;
            if (first.requestRevision != second.requestRevision || first.elementCount != second.elementCount)
                return false;
            float distance = 0;
            if (![first computeDistance:&distance toFeaturePrintObservation:second error:NULL] ||
                !isfinite(distance) || distance < 0)
                return false;
            *out = distance;
            return true;
        } @catch (NSException *exception) {
            (void)exception;
            return false;
        }
    }
}

void ia_probe_image_release(void *handle) {
    VNFeaturePrintObservation *owner = (__bridge_transfer VNFeaturePrintObservation *)handle;
    (void)owner;
}
