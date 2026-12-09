#import <AVFoundation/AVFoundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreMedia/CoreMedia.h>
#import <Foundation/Foundation.h>
#include <dispatch/dispatch.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

int32_t ia_probe_image_feature_from_cgimage(CGImageRef image, void **out, uint32_t *elements);

enum {
    video_success = 0,
    video_invalid = 1,
    video_limit = 2,
    video_vision_unavailable = 3,
    video_bytes_maximum = 16 * 1024 * 1024,
    video_edge_maximum = 1920,
    video_pixels_maximum = 1920 * 1080,
    video_duration_seconds_maximum = 30,
    metadata_wait_seconds = 5,
    frame_wait_seconds = 5,
    feature_edge_maximum = 512,
};

@interface IAProbeVideo : NSObject
@property (nonatomic, strong) AVAssetImageGenerator *generator;
@property (nonatomic) CMTime duration;
@property (nonatomic) int64_t durationMilliseconds;
@end

@implementation IAProbeVideo
@end

static int32_t validate_local_container(NSURL *url) {
    NSDictionary *values = [url resourceValuesForKeys:@[NSURLIsRegularFileKey,
                                                         NSURLIsSymbolicLinkKey,
                                                         NSURLFileSizeKey] error:NULL];
    if (![values[NSURLIsRegularFileKey] boolValue] ||
        [values[NSURLIsSymbolicLinkKey] boolValue] || !values[NSURLFileSizeKey])
        return video_invalid;
    uint64_t length = [values[NSURLFileSizeKey] unsignedLongLongValue];
    if (length > video_bytes_maximum)
        return video_limit;

    // Limit demuxing to files with an ISO Base Media / QuickTime file-type box.
    // Track, codec and duration validation belong to AVFoundation.
    NSFileHandle *file = [NSFileHandle fileHandleForReadingFromURL:url error:NULL];
    NSData *prefix = [file readDataUpToLength:16 error:NULL];
    [file closeAndReturnError:NULL];
    if (prefix.length != 16)
        return video_invalid;
    const uint8_t *bytes = prefix.bytes;
    uint32_t box = ((uint32_t)bytes[0] << 24) | ((uint32_t)bytes[1] << 16) |
                   ((uint32_t)bytes[2] << 8) | bytes[3];
    if (memcmp(bytes + 4, "ftyp", 4) != 0 || box < 16 || box > length || box % 4 != 0)
        return video_invalid;
    return video_success;
}

static int32_t load_keys(id<AVAsynchronousKeyValueLoading> object,
                         NSArray<NSString *> *keys, dispatch_time_t deadline) {
    dispatch_semaphore_t loaded = dispatch_semaphore_create(0);
    [object loadValuesAsynchronouslyForKeys:keys completionHandler:^{
        dispatch_semaphore_signal(loaded);
    }];
    if (dispatch_semaphore_wait(loaded, deadline) != 0)
        return video_limit;
    for (NSString *key in keys) {
        if ([object statusOfValueForKey:key error:NULL] != AVKeyValueStatusLoaded)
            return video_invalid;
    }
    return video_success;
}

static int32_t check_dimensions(CGSize size) {
    if (!isfinite(size.width) || !isfinite(size.height) || size.width < 1 || size.height < 1)
        return video_invalid;
    if (size.width > video_edge_maximum || size.height > video_edge_maximum ||
        size.width * size.height > video_pixels_maximum)
        return video_limit;
    return video_success;
}

static int32_t check_video_track(AVAssetTrack *video, dispatch_time_t deadline) {
    int32_t status = load_keys(video, @[@"formatDescriptions", @"naturalSize",
                                      @"preferredTransform"], deadline);
    if (status != video_success)
        return status;
    CGSize size = video.naturalSize;
    status = check_dimensions(size);
    if (status != video_success)
        return status;
    CGRect oriented = CGRectApplyAffineTransform((CGRect){CGPointZero, size}, video.preferredTransform);
    if (!isfinite(oriented.origin.x) || !isfinite(oriented.origin.y))
        return video_invalid;
    status = check_dimensions(oriented.size);
    if (status != video_success)
        return status;

    NSArray *formats = video.formatDescriptions;
    if (!formats.count)
        return video_invalid;
    for (id format in formats) {
        CMFormatDescriptionRef description = (__bridge CMFormatDescriptionRef)format;
        if (CFGetTypeID(description) != CMFormatDescriptionGetTypeID() ||
            CMFormatDescriptionGetMediaType(description) != kCMMediaType_Video ||
            CMFormatDescriptionGetMediaSubType(description) != kCMVideoCodecType_H264)
            return video_invalid;
        CMVideoDimensions dim = CMVideoFormatDescriptionGetDimensions(description);
        status = check_dimensions(CGSizeMake(dim.width, dim.height));
        if (status != video_success)
            return status;
    }
    return video_success;
}

// The caller passes a private, regular file and keeps it present until release.
int32_t ia_probe_video_open(const char *path, void **out, int64_t *duration_ms) {
    if (out)
        *out = NULL;
    if (duration_ms)
        *duration_ms = 0;
    if (!path || path[0] != '/' || !out || !duration_ms)
        return video_invalid;

    @autoreleasepool {
        @try {
            if (@available(macOS 14.0, *)) {
                NSString *nativePath = [[NSFileManager defaultManager]
                    stringWithFileSystemRepresentation:path length:strlen(path)];
                if (nativePath.length == 0)
                    return video_invalid;
                NSURL *url = [NSURL fileURLWithPath:nativePath isDirectory:NO];
                int32_t status = validate_local_container(url);
                if (status != video_success)
                    return status;
                NSDictionary *options = @{
                    AVURLAssetPreferPreciseDurationAndTimingKey : @YES,
                    AVURLAssetReferenceRestrictionsKey : @(AVAssetReferenceRestrictionForbidAll),
                };
                AVURLAsset *asset = [[AVURLAsset alloc] initWithURL:url options:options];
                dispatch_time_t deadline = dispatch_time(DISPATCH_TIME_NOW,
                                                          metadata_wait_seconds * (int64_t)NSEC_PER_SEC);
                status = load_keys(asset, @[@"duration", @"tracks", @"hasProtectedContent"], deadline);
                if (status != video_success) {
                    [asset cancelLoading];
                    return status;
                }
                if (asset.hasProtectedContent)
                    return video_invalid;
                CMTime duration = asset.duration;
                if (!CMTIME_IS_NUMERIC(duration) || duration.epoch != 0 ||
                    duration.timescale <= 0 || CMTimeCompare(duration, kCMTimeZero) <= 0)
                    return video_invalid;
                if (CMTimeCompare(duration, CMTimeMake(video_duration_seconds_maximum, 1)) > 0)
                    return video_limit;

                AVAssetTrack *video = nil;
                for (AVAssetTrack *track in asset.tracks) {
                    status = load_keys(track, @[@"selfContained"], deadline);
                    if (status != video_success) {
                        [asset cancelLoading];
                        return status;
                    }
                    if (!track.isSelfContained)
                        return video_invalid;
                    if ([track.mediaType isEqualToString:AVMediaTypeVideo]) {
                        if (video)
                            return video_invalid;
                        video = track;
                    }
                }
                if (!video)
                    return video_invalid;
                status = check_video_track(video, deadline);
                if (status != video_success) {
                    [asset cancelLoading];
                    return status;
                }

                AVAssetImageGenerator *generator = [[AVAssetImageGenerator alloc] initWithAsset:asset];
                generator.appliesPreferredTrackTransform = YES;
                generator.maximumSize = CGSizeMake(feature_edge_maximum, feature_edge_maximum);
                generator.requestedTimeToleranceBefore = kCMTimeZero;
                generator.requestedTimeToleranceAfter = kCMTimeZero;
                IAProbeVideo *state = [IAProbeVideo new];
                state.generator = generator;
                state.duration = duration;
                // Ceiling preserves each valid integer-millisecond request in the
                // half-open interval even when duration is fractional in ms.
                state.durationMilliseconds = CMTimeConvertScale(
                    duration, 1000, kCMTimeRoundingMethod_RoundTowardPositiveInfinity).value;
                *out = (__bridge_retained void *)state;
                *duration_ms = state.durationMilliseconds;
                return video_success;
            }
            return video_vision_unavailable;
        } @catch (NSException *exception) {
            (void)exception;
            return video_vision_unavailable;
        }
    }
}

// Calls for one handle are serialized by the caller.
int32_t ia_probe_video_feature(void *handle, int64_t requested_ms, void **feature,
                               uint32_t *elements, int64_t *actual_ms) {
    if (feature)
        *feature = NULL;
    if (elements)
        *elements = 0;
    if (actual_ms)
        *actual_ms = 0;
    if (!handle || !feature || !elements || !actual_ms)
        return video_invalid;

    @autoreleasepool {
        @try {
            IAProbeVideo *state = (__bridge IAProbeVideo *)handle;
            if (requested_ms < 0 || requested_ms >= state.durationMilliseconds)
                return video_invalid;
            if (@available(macOS 14.0, *)) {
                dispatch_semaphore_t ready = dispatch_semaphore_create(0);
                // The completion block owns its storage. After a timeout it
                // cannot write to the calling stack or Rust output pointers.
                __block id retainedImage = nil;
                __block CMTime actual = kCMTimeInvalid;
                [state.generator generateCGImageAsynchronouslyForTime:CMTimeMake(requested_ms, 1000)
                    completionHandler:^(CGImageRef image, CMTime time, NSError *error) {
                        if (image && !error) {
                            retainedImage = (__bridge id)image;
                            actual = time;
                        }
                        dispatch_semaphore_signal(ready);
                    }];
                dispatch_time_t deadline = dispatch_time(DISPATCH_TIME_NOW,
                                                          frame_wait_seconds * (int64_t)NSEC_PER_SEC);
                if (dispatch_semaphore_wait(ready, deadline) != 0) {
                    [state.generator cancelAllCGImageGeneration];
                    return video_limit;
                }
                CGImageRef image = (__bridge CGImageRef)retainedImage;
                if (!image || !CMTIME_IS_NUMERIC(actual) || actual.epoch != 0 ||
                    actual.timescale <= 0 || CMTimeCompare(actual, kCMTimeZero) < 0 ||
                    CMTimeCompare(actual, state.duration) >= 0 ||
                    CGImageGetWidth(image) > feature_edge_maximum ||
                    CGImageGetHeight(image) > feature_edge_maximum)
                    return video_invalid;
                int64_t rounded = CMTimeConvertScale(
                    actual, 1000, kCMTimeRoundingMethod_RoundHalfAwayFromZero).value;
                if (rounded < 0 || rounded >= state.durationMilliseconds)
                    return video_invalid;
                int32_t status = ia_probe_image_feature_from_cgimage(image, feature, elements);
                if (status == video_success)
                    *actual_ms = rounded;
                return status;
            }
            return video_vision_unavailable;
        } @catch (NSException *exception) {
            (void)exception;
            return video_vision_unavailable;
        }
    }
}

void ia_probe_video_release(void *handle) {
    IAProbeVideo *owner = (__bridge_transfer IAProbeVideo *)handle;
    (void)owner;
}
